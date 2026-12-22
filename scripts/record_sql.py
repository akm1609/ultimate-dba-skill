#!/usr/bin/env python3
"""Record every query a test suite sends to a disposable PostgreSQL or MySQL server, for check_plans.py.

  record_sql.py start  postgresql --disposable app_test -- psql "$TEST_URI"
  ... run the tests ...
  record_sql.py report postgresql --log-command "docker logs db" -- psql "$TEST_URI" > recorded-sql-report.json

Everything after -- is the psql or mysql command that connects as an administrator, such as docker exec -i db mysql -uroot.
Recording changes settings for the whole server, so --disposable must name every database on it.
The report holds SQL with its values removed, table names and row counts."""

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

# ---------- SQL text ----------

PG_TOKEN = re.compile(r"""(?P<drop>--[^\n]*|/\*.*?\*/)|(?P<keep>"(?:[^"]|"")*")
    |(?P<value>\b[eE]'(?:[^'\\]|\\.|'')*'|\b[bBxXnN]'[^']*'|'(?:[^']|'')*'|\$(?P<tag>\w*)\$.*?\$(?P=tag)\$|\$\d+|(?<![\w$"])\.?\d[\w.]*)""", re.S | re.X)
MY_TOKEN = re.compile(r"""(?P<drop>--(?=\s|$)[^\n]*|\#[^\n]*|/\*.*?\*/)|(?P<keep>`(?:[^`]|``)*`)
    |(?P<value>\b[bBxXnN]'[^']*'|'(?:[^'\\]|\\.|'')*'|"(?:[^"\\]|\\.|"")*"|(?<![\w$`])\.?\d[\w.]*)""", re.S | re.X)


def shape_of(sql, engine):
    """The statement with every value replaced by ? and comments removed."""
    def replace(match):
        return " " if match["drop"] else match["keep"] or "?"
    text = (PG_TOKEN if engine == "postgresql" else MY_TOKEN).sub(replace, sql)
    text = re.sub(r"\s+", " ", text).strip().rstrip("; ")
    text = re.sub(r"([(\[])\s*\?(?:\s*,\s*\?)+\s*([)\]])", r"\1?\2", text)
    return re.sub(r"\(\s*\?\s*\)(?:\s*,\s*\(\s*\?\s*\))+", "(?)", text)


def cleanup(shape):
    return re.fullmatch(r"delete from \S+", shape, re.I) is not None


# ---------- Conditions printed in plans ----------

NAME = r'(?:"(?:[^"]|"")+"|`[^`]+`|[A-Za-z_][\w$]*)'
REF = rf"{NAME}(?:\.{NAME})+"
SIDE = rf"\(*({REF})\)*(?:::(?:text|character varying|varchar|bpchar))?"
LEFT = re.compile(rf"{SIDE}\s*(?:<=>|<=|>=|=|<(?!>)|>|in\b|between\b|is null\b)\s*(.*)", re.I | re.S)
RIGHT = re.compile(rf"(.*?)\s*(?:<=>|<=|>=|=|(?<!<)>|<)\s*{SIDE}\)*", re.I | re.S)


def split(text, word):
    """Split on a keyword outside parentheses, after removing parentheses around the whole text."""
    text = text.strip()
    while text.startswith("("):
        depth = 0
        for end, char in enumerate(text):
            depth += (char == "(") - (char == ")")
            if depth == 0:
                break
        if end != len(text) - 1:
            break
        text = text[1:-1].strip()
    parts, depth, last = [], 0, 0
    for match in re.finditer(rf"[()]|\b{word}\b", text, re.I):
        if match[0] in "()":
            depth += 1 if match[0] == "(" else -1
        elif depth == 0:
            parts.append(text[last:match.start()])
            last = match.end()
    return parts + [text[last:]]


def column(ref):
    return tuple(part.strip('"`') for part in re.findall(NAME, ref)[-2:])


def comparison(term):
    """Return (column, other column or None, compared with a bare number) if an index on the column could serve the term."""
    term = split(term, "and")[0].strip()
    match = LEFT.fullmatch(term)
    ref, other = (match[1], match[2]) if match else (None, None)
    if not match:
        match = RIGHT.fullmatch(term)
        if not match:
            return None
        ref, other = match[2], match[1]
    joined = re.fullmatch(SIDE, other.strip())
    if joined:
        return column(ref), column(joined[1]), False
    if re.search(REF, other):
        return None
    return column(ref), None, re.match(r"\(*-?\d", other.strip()) is not None


def comparisons(text):
    """One list of alternatives for each condition that must hold."""
    text = re.sub(r"'(?:[^'\\]|\\.|'')*'", "'?'", text)
    for term in split(text, "and"):
        nested = split(term, "or")
        if len(nested) == 1 and len(split(term, "and")) > 1:
            yield from comparisons(term)
        else:
            yield [comparison(x) for x in nested]


# ---------- Verdicts shared by both engines ----------

def unbounded(tables, conditions):
    """Tables that are read from start to end because nothing the query says can use an index.

    Small fixtures make a planner walk a table although an index fits. Such a walk is excused when a condition could
    have used an index, so that the verdict depends on the indexes and not on the fixture size."""
    leading = {}
    for t in tables:
        leading.setdefault(t["alias"], {}).update(t["leading"])
    terms = [group for text in conditions for group in comparisons(text)]

    def served(item):
        if not item or item[1]:
            return False
        (alias, name), _, number = item
        # MySQL cannot use an index on a text column that is compared with a number.
        return name in leading.get(alias, {}) and not (number and leading[alias][name])

    filtered = {group[0][0][0] for group in terms if all(served(item) for item in group)}
    joins = [item for group in terms if len(group) == 1 for item in group if item and item[1]]
    anchored = bool(filtered) or any(t["access"] == "bounded" for t in tables)
    joinable = {alias for left, right, _ in joins for alias, name in (left, right) if name in leading.get(alias, {})}
    found = []
    for t in tables:
        if t["access"] == "scan" or (t["access"] == "walk" and t["alias"] not in filtered
                                     and not (anchored and t["alias"] in joinable)):
            if not t["first_rows"] and t["table"] not in found:
                found.append(t["table"])
    return found


def worst(pairs):
    """Drop pairs that read no more rows for no fewer results than another."""
    kept = []
    for read, result in sorted(set(pairs), key=lambda p: (p[1], -p[0])):
        if not kept or read > kept[-1][0]:
            kept.append((read, result))
    return [list(p) for p in kept]


class Recording:
    def __init__(self, engine):
        self.engine, self.operations, self.shapes = engine, 0, {}

    def entry(self, shape):
        return self.shapes.setdefault(shape, {"shape": shape, "calls": 0, "scan": [], "sort": [], "examined": [],
                                              "unread": [], "unjudged": []})

    def add(self, shape, **found):
        entry = self.entry(shape)
        for key, values in found.items():
            entry[key] += [v for v in values if v not in entry[key]]

    def report(self):
        for entry in self.shapes.values():
            entry["sort"], entry["examined"] = worst(map(tuple, entry["sort"])), worst(map(tuple, entry["examined"]))
        return {"recorded": {"engine": self.engine, "operations": self.operations, "shapes": list(self.shapes.values())}}


# ---------- PostgreSQL: auto_explain in the server log ----------

GROUPING = {"Aggregate", "Group", "WindowAgg", "SetOp", "Unique"}
BLOCKING = GROUPING | {"Sort", "Incremental Sort", "Hash", "Materialize", "Memoize", "Recursive Union"}
CONDITIONS = ("Filter", "Join Filter", "Hash Cond", "Merge Cond", "Index Cond")
SYSTEM_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast"}


def walk(node):
    yield node
    for child in node.get("Plans", []):
        yield from walk(child)


def total(node, key):
    return float(node.get(key, 0)) * float(node.get("Actual Loops", 0))


def index_use(node, alias, indexes, schema):
    """bounded: starts from a value. dependent: from another table's row. walk: reads the whole index."""
    kind = node["Node Type"]
    if kind in ("BitmapAnd", "BitmapOr"):
        uses = [index_use(child, alias, indexes, schema) for child in node["Plans"]]
        order = ("bounded", "dependent", "walk") if kind == "BitmapAnd" else ("walk", "dependent", "bounded")
        return next(u for u in order if u in uses)
    text = re.sub(r"'(?:[^']|'')*'", "'?'", node.get("Index Cond", ""))
    refs = [column(r) for r in re.findall(REF, text)]
    lead = indexes.get((schema, node.get("Index Name")), {}).get("lead")
    if not text or (lead and lead not in [name for _, name in refs]):
        return "walk"
    return "dependent" if any(a != alias for a, _ in refs) else "bounded"


def judge_postgresql(plan, catalog):
    tables, notes, pairs, sorts = [], [], [], []
    conditions = [n[key] for n in walk(plan) for key in CONDITIONS if key in n]

    def visit(node, limited):
        kind = node["Node Type"]
        if kind == "Limit":
            limited = True
        elif kind in BLOCKING:
            limited = False
        if "Relation Name" in node and kind != "ModifyTable":
            schema, name = node.get("Schema", ""), node["Relation Name"]
            if schema not in SYSTEM_SCHEMAS and not schema.startswith("pg_temp"):
                kept = total(node, "Actual Rows")
                read = kept + total(node, "Rows Removed by Filter") + total(node, "Rows Removed by Index Recheck")
                pairs.append((round(read), round(kept)))
                label = f"{schema}.{name}"
                if kind == "Foreign Scan":
                    notes.append(f"{label} is a foreign table")
                elif label not in catalog["tables"]:
                    notes.append(f"{label} did not exist when the report was made")
                else:
                    access = ("scan" if kind == "Seq Scan" else
                              index_use(node, node["Alias"], catalog["indexes"], schema) if kind in ("Index Scan", "Index Only Scan")
                              else index_use(node["Plans"][0], node["Alias"], catalog["indexes"], schema) if kind == "Bitmap Heap Scan"
                              else "bounded")
                    tables.append({"table": label, "alias": node["Alias"], "access": access,
                                   "leading": catalog["tables"][label], "first_rows": limited and "Filter" not in node})
        for child in node.get("Plans", []):
            relation = child.get("Parent Relationship")
            # EXISTS (SELECT 1 FROM t) stops at the first row.
            first = relation == "InitPlan" and float(child.get("Actual Rows", 0)) <= 1 and "Filter" not in child
            visit(child, first or limited and relation in ("Outer", "Member", "Subquery"))

    visit(plan, False)
    if not tables and not notes:
        return None
    kinds = {n["Node Type"] for n in walk(plan)}
    if not kinds & (GROUPING | {"ModifyTable"}):
        pairs.append((sum(read for read, _ in pairs), round(total(plan, "Actual Rows"))))
    node = plan
    while node["Node Type"] in ("Limit", "LockRows", "Result", "Subquery Scan", "Gather Merge") and node.get("Plans"):
        node = node["Plans"][0]
    if node["Node Type"] == "Sort":
        source, below = node["Plans"][0], node["Plans"][0]
        while below.get("Plans") and below["Node Type"] not in GROUPING:
            below = below["Plans"][0]
        rows = round(total(source, "Actual Rows")), round(total(node, "Actual Rows"))
        # A sort on computed groups cannot use an index, and sorting rows that are all returned is cheap.
        if below["Node Type"] not in GROUPING and rows[0] > rows[1]:
            sorts.append(rows)
    return {"scan": unbounded(tables, conditions), "sort": sorts, "examined": pairs, "unjudged": notes}


class PostgreSQL:
    ARGS = ["-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-f", "-"]
    SETTINGS = {
        "auto_explain.log_min_duration": "0", "auto_explain.log_analyze": "on", "auto_explain.log_timing": "off",
        "auto_explain.log_format": "json", "auto_explain.log_verbose": "on", "auto_explain.log_nested_statements": "on",
        "auto_explain.sample_rate": "1", "session_preload_libraries": "auto_explain", "log_line_prefix": "[dba %d] ",
        # Without sequential scans the planner uses any index that fits, even on a fixture of ten rows.
        "enable_seqscan": "off", "max_parallel_workers_per_gather": "0", "jit": "off", "lc_messages": "C",
    }
    CATALOG = """SELECT json_build_object('db', current_database(), 'tables', (SELECT coalesce(json_agg(n.nspname || '.' || c.relname), '[]')
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN ('r','p','m','f') AND n.nspname NOT IN ('pg_catalog','information_schema')),
      'indexes', (SELECT coalesce(json_agg(json_build_array(n.nspname, t.relname, x.relname, a.attname, i.indpred IS NULL AND m.amname IN ('btree','hash'),
        m.amname = 'btree')), '[]')
      FROM pg_index i JOIN pg_class x ON x.oid = i.indexrelid JOIN pg_class t ON t.oid = i.indrelid JOIN pg_namespace n ON n.oid = t.relnamespace
      JOIN pg_am m ON m.oid = x.relam LEFT JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = i.indkey[0] AND i.indkey[0] > 0
      WHERE i.indisvalid AND n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')));"""

    def __init__(self, run):
        self.run = run

    def settings(self):
        names = ", ".join(f"'{n}', current_setting('{n}', true)" for n in self.SETTINGS)
        return json.loads(self.run(f"SELECT json_build_object({names});"))

    def server(self):
        return json.loads(self.run("""SELECT json_build_object('databases', (SELECT json_agg(datname) FROM pg_database
          WHERE NOT datistemplate AND datname <> 'postgres'), 'admin', (SELECT rolsuper FROM pg_roles WHERE rolname = current_user),
          'clients', (SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend' AND pid <> pg_backend_pid()),
          'log', current_setting('log_destination'));"""))

    def start(self):
        if "stderr" not in self.server()["log"]:
            raise ValueError("log_destination must include stderr")
        self.run("LOAD 'auto_explain';\n" + "".join(f"ALTER SYSTEM SET {k} = '{v}';\n" for k, v in self.SETTINGS.items())
                 + "SELECT pg_reload_conf();")
        for _ in range(50):
            if self.settings() == self.SETTINGS:
                break
            time.sleep(0.1)
        else:
            self.stop()
            raise ValueError("the server kept its own settings: remove them from its command line, database and role")
        self.mark("start")

    def mark(self, word):
        mark = f"dba-record-{word} {uuid.uuid4().hex}"
        self.run(f"DO $$ BEGIN RAISE LOG '{mark}'; END $$;")
        return mark

    def stop(self):
        self.run("LOAD 'auto_explain';\n" + "".join(f"ALTER SYSTEM RESET {k};\n" for k in self.SETTINGS)
                 + "SELECT pg_reload_conf();")

    def lines(self, source, mark):
        for _ in range(20):  # the log may arrive a moment later
            text = source()
            if mark in text:
                return text.split(mark)[0].splitlines()
            time.sleep(0.5)
        raise ValueError("the log does not contain this recording: check --log or --log-command")

    def report(self, source):
        intact = self.settings() == self.SETTINGS
        mark = self.mark("stop")
        self.stop()
        if not intact:
            raise ValueError("incomplete recording: it was not started, or its settings changed. Record again")
        lines = self.lines(source, mark)
        begin = max((i for i, line in enumerate(lines) if "dba-record-start " in line), default=None)
        if begin is None:
            raise ValueError("incomplete recording: the start of the log is missing. Give the whole log")
        catalogs = self.catalogs()
        recording, block, database, damaged = Recording("postgresql"), None, None, 0
        for line in lines[begin:]:
            header = re.search(r"duration: [\d.]+ ms  plan:", line)
            if header:
                damaged += block is not None
                opened = re.fullmatch(r"\[dba (.*?)\] LOG:  (?:\w{5}: )?duration: [\d.]+ ms  plan:", line)
                damaged += opened is None
                block, database = ([], opened[1]) if opened else (None, None)
            elif block is not None:
                block.append(line)
                if line == "\t}":
                    try:
                        explained = json.loads("".join(block))
                        self.add(recording, explained["Query Text"], explained["Plan"], database, catalogs)
                    except (json.JSONDecodeError, KeyError):
                        damaged += 1
                    block = None
        if damaged or block is not None:
            raise ValueError(f"incomplete recording: {damaged or 1} plans in the log are mixed with other output. "
                             "Start the server with logging_collector=on and pass its log file")
        return recording

    def add(self, recording, sql, plan, database, catalogs):
        shape = shape_of(sql, "postgresql")
        if cleanup(shape):
            return
        found = judge_postgresql(plan, catalogs.get(database, {"tables": {}, "indexes": {}}))
        if found is None:
            return
        if database not in catalogs:
            raise ValueError(f"incomplete recording: database {database} was dropped before the report. Keep it, for example "
                             "with --reuse-db or --keepdb")
        if "OPERATOR(pg_catalog.=)" in shape and " FROM ONLY " in shape:
            shape = "foreign key check: " + shape
        recording.operations += 1
        recording.entry(shape)["calls"] += 1
        recording.add(shape, **found)

    def catalogs(self):
        names = self.server()["databases"] + ["postgres"]
        script = "".join('\\connect "{}"\n{}\n'.format(n.replace('"', '""'), self.CATALOG) for n in names)
        result = {}
        for line in self.run(script).splitlines():
            found = json.loads(line)
            tables = {t: {} for t in found["tables"]}
            for schema, table, _, lead, usable, _ in found["indexes"]:
                if usable and lead:
                    tables.setdefault(f"{schema}.{table}", {})[lead] = False
            result[found["db"]] = {"tables": tables, "indexes": {
                (schema, name): {"lead": lead if ordered else None} for schema, _, name, lead, _, ordered in found["indexes"]}}
        return result


# ---------- MySQL: the slow log with a zero threshold ----------

AGGREGATE = re.compile(r"\b(?:count|sum|avg|min|max|group_concat|json_arrayagg|json_objectagg|std\w*|var\w*|bit_\w+)\s*\(|\bgroup\s+by\b|\bdistinct\b", re.I)
MY_SYSTEM = {"mysql", "sys", "information_schema", "performance_schema"}


def ordered_by_index(shape, conditions, columns):
    """An index returns the last ORDER BY in order. On a few rows MySQL sorts anyway, because that is cheaper."""
    order = re.search(r".*\border by (.+?)(?: limit .*)?$", shape, re.I)
    names = [re.fullmatch(rf"(?:{NAME}\.)*({NAME})(?: (?:asc|desc))?", part.strip(), re.I) for part in order[1].split(",")] if order else [None]
    if None in names:
        return False
    wanted = [n[1].strip("`").lower() for n in names]
    equal = {group[0][0][1].lower() for text in conditions for group in comparisons(text)
             if len(group) == 1 and group[0] and not group[0][1]}
    for table, indexes in columns.items():
        if not re.search(rf"(?<![\w$]){re.escape(table)}(?![\w$])", shape):
            continue
        for index in indexes.values():
            start = next((i for i, name in enumerate(index) if name.lower() not in equal), len(index))
            if [name.lower() for name in index[start:start + len(wanted)]] == wanted:
                return True
    return False


def judge_mysql(plan, shape, indexes, columns):
    tables, conditions, sorted_rows = [], [], []

    def visit(node, block):
        if isinstance(node, list):
            for item in node:
                visit(item, block)
            return
        if not isinstance(node, dict):
            return
        block = node.get("select_id", block)
        if node.get("using_filesort") and "table" not in node.get("grouping_operation", {}) and block == 1:
            sorted_rows.append(True)
        if "table_name" in node:
            alias, access = node["table_name"], node.get("access_type")
            if "attached_condition" in node:
                conditions.append(node["attached_condition"])
            if access and not alias.startswith("<") and not node.get("insert") and "materialized_from_subquery" not in node:
                refs = [r for r in node.get("ref", []) if "." in r]
                for own, ref in zip(node.get("used_key_parts", []), node.get("ref", [])):
                    other = "`" + "`.`".join(ref.split(".")[-2:]) + "`" if "." in ref else "?"
                    conditions.append(f"`{alias}`.`{own}` = {other}")
                leading = {}
                for key in node.get("possible_keys", []):
                    leading.update(indexes.get(key, {}))
                kind = "walk" if access in ("ALL", "index") else "dependent" if refs else "bounded"
                tables.append({"table": alias, "alias": alias, "access": kind, "leading": leading, "block": block,
                               "first_rows": False, "filtered": "attached_condition" in node})
        for value in node.values():
            visit(value, block)

    visit(plan, 1)
    limited = re.search(r"\blimit\b(?!.*\))", shape, re.I) is not None
    if limited and sorted_rows and ordered_by_index(shape, conditions, columns):
        sorted_rows.clear()
    streams = limited and not sorted_rows and not AGGREGATE.search(shape)
    if tables and streams and tables[0]["block"] == 1 and not tables[0]["filtered"]:
        tables[0]["first_rows"] = True
    return tables, unbounded(tables, conditions), limited and bool(sorted_rows) and not AGGREGATE.search(shape)


class MySQL:
    ARGS = ["--batch", "--raw", "--skip-column-names", "--default-character-set=utf8mb4"]
    MARK = "dba-record-start"
    STATE = """SELECT JSON_OBJECT('on', @@global.slow_query_log, 'output', @@global.log_output, 'time', @@global.long_query_time,
      'limit', @@global.min_examined_row_limit);"""
    READY = {"on": 1, "output": "TABLE", "time": 0, "limit": 0}
    SYSTEM = ", ".join(f"'{s}'" for s in sorted(MY_SYSTEM))

    def __init__(self, run):
        self.run = run

    def server(self):
        return json.loads(self.run(f"""SELECT JSON_OBJECT('databases', (SELECT JSON_ARRAYAGG(schema_name) FROM information_schema.schemata
          WHERE schema_name NOT IN ({self.SYSTEM})), 'admin', 1, 'clients', (SELECT COUNT(*) FROM performance_schema.threads
          WHERE type = 'FOREGROUND' AND processlist_user IS NOT NULL AND processlist_user <> 'event_scheduler'
          AND processlist_command <> 'Daemon' AND processlist_id <> CONNECTION_ID()));"""))

    def start(self):
        self.run("""SET GLOBAL slow_query_log = 0; SET GLOBAL log_output = 'TABLE'; TRUNCATE mysql.slow_log;
          TRUNCATE performance_schema.events_statements_summary_by_digest;
          SET GLOBAL long_query_time = 0; SET GLOBAL min_examined_row_limit = 0; SET GLOBAL slow_query_log = 1;""")
        self.run(f"SELECT '{self.MARK}';")

    def stop(self):
        self.run("""SET GLOBAL slow_query_log = 0; SET GLOBAL log_output = DEFAULT; SET GLOBAL long_query_time = DEFAULT;
          SET GLOBAL min_examined_row_limit = DEFAULT;""")

    def report(self, _):
        state = json.loads(self.run(self.STATE))
        self.stop()
        if state != self.READY:
            raise ValueError("incomplete recording: it was not started, or its settings changed. Record again")
        rows = [json.loads(line) for line in self.run("""SELECT JSON_OBJECT('db', db, 'read', rows_examined, 'sent', rows_sent,
          'sql', CONVERT(sql_text USING utf8mb4)) FROM mysql.slow_log;""").splitlines()]
        if not any(self.MARK in r["sql"] for r in rows):
            raise ValueError("incomplete recording: the slow log was emptied. Record again")
        databases = set(self.server()["databases"] or [])
        recording, samples = Recording("mysql"), {}
        for row in rows:
            sql, shape = row["sql"], shape_of(row["sql"], "mysql")
            word = re.match(r"\(*\s*(\w+)", shape)
            word = word[1].lower() if word else ""
            if row["db"] in MY_SYSTEM or re.search(r"\b(?:%s)`?\s*\.\s*`?\w" % "|".join(MY_SYSTEM), shape, re.I):
                continue
            if word == "call":
                recording.operations += 1
                recording.entry(shape)["calls"] += 1
                recording.add(shape, unjudged=["MySQL does not log the statements inside a stored procedure"])
                continue
            if word not in ("select", "with", "update", "delete", "insert", "replace", "table") or cleanup(shape):
                continue
            if word in ("insert", "replace") and not re.search(r"\b(?:select|table)\b", shape, re.I):
                continue
            sample = samples.setdefault(shape, {"calls": 0, "pairs": [], "write": word in ("update", "delete"), **row})
            sample["calls"] += 1
            if word in ("select", "with", "table"):
                sample["pairs"].append((row["read"], row["sent"]))
            if row["read"] > sample["read"]:
                sample.update(sql=sql, read=row["read"], db=row["db"])
        self.judge(recording, samples, databases)
        return recording

    def judge(self, recording, samples, databases):
        gone = sorted({s["db"] for s in samples.values() if s["db"] and s["db"] not in databases})
        if gone:
            raise ValueError(f"incomplete recording: database {', '.join(gone)} was dropped before the report. Keep it")
        catalog, columns = {}, {}
        for line in self.run(f"""SELECT JSON_ARRAY(s.table_schema, s.table_name, s.index_name, s.seq_in_index, s.column_name, c.data_type IN ('char','varchar','tinytext','text',
          'mediumtext','longtext','enum','set')) FROM information_schema.statistics s JOIN information_schema.columns c
          ON c.table_schema = s.table_schema AND c.table_name = s.table_name AND c.column_name = s.column_name
          WHERE s.is_visible = 'YES' AND s.table_schema NOT IN ({self.SYSTEM})
          ORDER BY s.table_schema, s.table_name, s.index_name, s.seq_in_index;""").splitlines():
            schema, table, index, position, name, text = json.loads(line)
            columns.setdefault(schema, {}).setdefault(table, {}).setdefault(index, []).append(name)
            if position == 1:
                catalog.setdefault(schema, {}).setdefault(index, {})[name] = bool(text)
        version = tuple(int(x) for x in re.findall(r"\d+", self.run("SELECT VERSION();"))[:2])
        script = ["SET SESSION explain_json_format_version = 1;"] if version >= (8, 3) else []
        for number, (shape, sample) in enumerate(samples.items()):
            # A statement the client would split must never be sent.
            whole = ";" not in MY_TOKEN.sub("?", sample["sql"].strip().rstrip("; \n"))
            sample["mark"] = f"dba-explain-{number}-"
            script.append(f"SELECT '{sample['mark']}';")
            if whole:
                use = "USE `{}`;\n".format(sample["db"].replace("`", "``")) if sample["db"] else ""
                script.append(f"{use}EXPLAIN FORMAT=JSON {sample['sql'].strip().rstrip('; ')}\n;")
            if sample["write"]:
                text = sample["sql"].encode().hex()
                script.append(f"SELECT CONCAT('dba-written ', JSON_ARRAY(SUM_ROWS_EXAMINED DIV COUNT_STAR, SUM_ROWS_AFFECTED DIV COUNT_STAR)) "
                              f"FROM performance_schema.events_statements_summary_by_digest "
                              f"WHERE DIGEST = STATEMENT_DIGEST(CONVERT(0x{text} USING utf8mb4)) LIMIT 1;")
        output = self.run("\n".join(script) + "\nSELECT 'dba-explain-end';", force=True) if samples else ""
        if samples and "dba-explain-end" not in output:
            raise ValueError("the server stopped answering while plans were read")
        for shape, sample in samples.items():
            text = output.split(sample["mark"], 1)[1].split("\ndba-explain-", 1)[0]
            written = re.search(r"^dba-written (.*)$", text, re.M)
            text = re.sub(r"^dba-written .*$", "", text, flags=re.M).strip()
            try:
                tables, scans, sort = judge_mysql(json.loads(text), shape, catalog.get(sample["db"], {}),
                                                  columns.get(sample["db"], {}))
            except json.JSONDecodeError:
                recording.operations += sample["calls"]
                recording.entry(shape)["calls"] = sample["calls"]
                recording.add(shape, unread=["EXPLAIN failed: the table is gone, or the statement needs the test's session"])
                continue
            # Drivers ask for the version and settings. Counting those would let a run without real queries pass.
            if not tables and ("message" not in text or "No tables used" in text):
                continue
            recording.operations += sample["calls"]
            recording.entry(shape)["calls"] = sample["calls"]
            pairs = [] if AGGREGATE.search(shape) else sample["pairs"]
            recording.add(shape, scan=scans, examined=pairs + ([tuple(json.loads(written[1]))] if written else []),
                          # MySQL counts a row again when it returns it after a sort.
                          sort=[(read - sent, sent) for read, sent in sample["pairs"] if read - sent > sent] if sort else [])


# ---------- Command line ----------

def main():
    own, client = sys.argv[1:], []
    if "--" in own:
        own, client = own[:own.index("--")], own[own.index("--") + 1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("start", "report", "stop"))
    parser.add_argument("engine", choices=("postgresql", "mysql"))
    parser.add_argument("--disposable", help="start: every database on the server, separated by commas")
    parser.add_argument("--log", type=Path, help="report postgresql: the server log file")
    parser.add_argument("--log-command", help='report postgresql: a command that prints the server log, such as "docker logs db"')
    args = parser.parse_args(own)
    if not client:
        parser.error("add -- and the psql or mysql command that connects as an administrator")
    kind = PostgreSQL if args.engine == "postgresql" else MySQL

    def run(sql, force=False):
        done = subprocess.run(client + kind.ARGS + (["--force"] if force else []), input=sql.encode(), capture_output=True)
        if done.returncode and not force:
            raise ValueError(f"{client[0]} failed: {done.stderr.decode(errors='replace').strip()}")
        return done.stdout.decode(errors="replace").strip()

    def source():
        if args.log:
            return args.log.read_text(encoding="utf-8", errors="replace")
        done = subprocess.run(shlex.split(args.log_command), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True)
        return done.stdout.decode(errors="replace")

    try:
        recorder = kind(run)
        if args.step == "start":
            for _ in range(10):  # a health check may be connected for a moment
                server = recorder.server()
                if not server["clients"]:
                    break
                time.sleep(0.5)
            if set(server["databases"] or []) != {n.strip() for n in (args.disposable or "").split(",") if n.strip()}:
                raise ValueError("recording changes the whole server, so --disposable must name every database on it: "
                                 + ",".join(server["databases"] or []))
            if not server["admin"]:
                raise ValueError("connect as a superuser")
            if server["clients"]:
                raise ValueError(f"{server['clients']} other connections are open and would not be recorded: start recording before the application")
            recorder.start()
            print(f"recording {args.engine}")
        elif args.step == "stop":
            recorder.stop()
            print("stopped, settings restored to their defaults")
        else:
            if args.engine == "postgresql" and bool(args.log) == bool(args.log_command):
                raise ValueError("give either --log or --log-command")
            print(json.dumps(recorder.report(source).report(), indent=1))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
