"""Offline tests using isolated directories and the Python standard library."""

import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from check_audit import problems
from check_mongo_plans import verdicts
from check_mongo_recorded import unexpected
from check_sql_recorded import wrong_verdicts
from scripts.check_plans import read, shape_id
from scripts.record_sql import PostgreSQL, shape_of
from scripts.install_project import AUDITOR, SKILL, skill_files
from tools.build import build

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "assets/project"
FIXTURES = ROOT / "tests/fixtures/audit"
ALL_RULES = "AGENTS.md,CLAUDE.md,GEMINI.md"


class SkillTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def cli(self, script, *args, code=0):
        result = subprocess.run(
            [sys.executable, ROOT / "scripts" / script, *args],
            cwd=self.work, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def test_package(self):
        build(self.work)
        package = self.work / "dba.zip"
        original = package.read_bytes()
        build(self.work)
        self.assertEqual(original, package.read_bytes())
        with zipfile.ZipFile(package) as bundle:
            self.assertIsNone(bundle.testzip())
            self.assertEqual(set(bundle.namelist()), {"dba/" + f.as_posix() for f in skill_files()})
            for f in skill_files():
                self.assertEqual(bundle.read("dba/" + f.as_posix()), (ROOT / f).read_bytes())
        knowledge = (self.work / "knowledge.txt").read_text()
        for file in (ROOT / "references").iterdir():
            if file.suffix == ".md":
                self.assertIn(f"# references/{file.name}\n", knowledge)
        self.assertLessEqual(len((self.work / "instructions.txt").read_text()), 8000)
        description = (ROOT / "SKILL.md").read_text().split('description: "')[1].split('"\n')[0]
        self.assertLessEqual(len(description), 1024)
        self.assertFalse(any(n.startswith(("dba/tests/", "dba/evals/")) for n in bundle.namelist()))

    def test_install_preserves_project_and_repeats(self):
        instructions = self.work / "AGENTS.md"
        instructions.write_bytes(b"# Local rules\r\n")
        self.cli("install_project.py", self.work)
        self.assertEqual(list(self.work.iterdir()), [instructions])
        for _ in range(2):
            self.cli("install_project.py", self.work, "--apply", "--github-actions",
                     "--claude-agents", "--instruction-files", ALL_RULES)
        self.assertTrue(instructions.read_bytes().startswith(b"# Local rules\r\n"))
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            self.assertEqual((self.work / name).read_text().count("<!-- dba:begin -->"), 1)
        self.assertTrue((self.work / ".github/workflows/db-performance.yml").is_file())
        self.assertEqual((self.work / ".claude/agents/dba-schema-auditor.md").read_bytes(),
                         (ROOT / AUDITOR).read_bytes())
        for file in skill_files():
            self.assertEqual((self.work / SKILL / file).read_bytes(), (ROOT / file).read_bytes())
        self.cli(self.work / SKILL / "scripts/check_performance.py",
                 PROJECT / "budgets.example.json", PROJECT / "report.example.json")

    def test_installed_gate_detects_n_plus_one(self):
        self.cli("install_project.py", self.work, "--apply", "--instruction-files", "AGENTS.md")
        guard = self.work / SKILL / "scripts/check_performance.py"
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE orders(id INTEGER PRIMARY KEY);
            CREATE TABLE payments(order_id INTEGER, amount INTEGER);
            INSERT INTO orders VALUES (1),(2),(3);
            INSERT INTO payments VALUES (1,2),(1,4),(2,9);
        """)
        statements = []
        db.set_trace_callback(statements.append)
        expected = db.execute("""
            SELECT o.id, coalesce(sum(p.amount), 0) FROM orders o
            LEFT JOIN payments p ON o.id=p.order_id GROUP BY o.id ORDER BY o.id
        """).fetchall()
        baseline = len(statements)
        policy = self.work / "policy.json"
        policy.write_text(json.dumps({"context": "sqlite-orders", "workloads": {
            "payments": {"min_samples": 1, "metrics": {
                "calls": {"max": 1, "baseline": baseline, "max_regression_pct": 0}
            }}
        }}))

        def submit(code):
            report = self.work / "report.json"
            report.write_text(json.dumps({"context": "sqlite-orders", "workloads": {
                "payments": {"samples": 1, "errors": 0, "metrics": {"calls": len(statements)}}
            }}))
            self.cli(guard, policy, report, code=code)

        submit(0)
        statements.clear()
        actual = [
            (key, db.execute("SELECT coalesce(sum(amount), 0) FROM payments WHERE order_id=?",
                             (key,)).fetchone()[0])
            for key, in db.execute("SELECT id FROM orders ORDER BY id")
        ]
        self.assertEqual(expected, actual)
        self.assertEqual(len(statements), 4)
        submit(1)

    def test_install_defaults_to_existing_instruction_files(self):
        self.cli("install_project.py", self.work, "--apply", code=2)
        self.cli("install_project.py", self.work, "--instruction-files", "README.md", code=2)
        self.assertEqual(list(self.work.iterdir()), [])
        claude = self.work / "CLAUDE.md"
        claude.write_text("# Team rules\n")
        self.cli("install_project.py", self.work, "--apply")
        self.assertIn("<!-- dba:begin -->", claude.read_text())
        self.assertFalse((self.work / "AGENTS.md").exists() or (self.work / "GEMINI.md").exists())
        self.assertFalse((self.work / ".claude/agents").exists())

    def test_install_conflict_before_any_writes(self):
        path = self.work / "GEMINI.md"
        path.write_text("<!-- dba:begin -->\nCustom local instructions\n<!-- dba:end -->")
        self.cli("install_project.py", self.work, "--apply", code=2)
        self.assertEqual(list(self.work.iterdir()), [path])

    def test_install_refuses_symlink(self):
        (self.work / "CLAUDE.md").symlink_to("unrelated.md")
        self.cli("install_project.py", self.work, "--apply", code=2)
        self.assertFalse((self.work / "unrelated.md").exists())

    def gate(self, report, code, policy=None):
        candidate = self.work / "report.json"
        candidate.write_text(json.dumps(report))
        return self.cli("check_performance.py", policy or PROJECT / "budgets.example.json",
                        candidate, code=code)

    def test_gate_comparison(self):
        report = json.loads((PROJECT / "report.example.json").read_text())
        run = report["workloads"]["tenant_feed"]
        metrics = run["metrics"]
        metrics.update(p95_ms=21, writes_per_sec=970)
        self.gate(report, 0)
        metrics.update(p95_ms=21.01, writes_per_sec=969, logical_reads_per_call=81)
        result = self.gate(report, 1)
        for metric in metrics:
            self.assertIn(metric, result.stderr)
        # A stricter absolute budget wins even if the relative change would pass.
        policy = json.loads((PROJECT / "budgets.example.json").read_text())
        policy["workloads"]["tenant_feed"]["metrics"]["p95_ms"]["max"] = 20
        path = self.work / "policy.json"
        path.write_text(json.dumps(policy))
        self.gate(json.loads((PROJECT / "report.example.json").read_text()), 1, path)

    def test_gate_rejects_inadequate_evidence(self):
        for key, value, code in (("errors", 1, 1), ("samples", 999, 1),
                                 ("samples", True, 2), ("metrics", {}, 2)):
            report = json.loads((PROJECT / "report.example.json").read_text())
            report["workloads"]["tenant_feed"][key] = value
            self.gate(report, code)
        for value in (False, float("nan"), -5, "10"):
            report = json.loads((PROJECT / "report.example.json").read_text())
            report["workloads"]["tenant_feed"]["metrics"]["p95_ms"] = value
            self.gate(report, 2)
        report = json.loads((PROJECT / "report.example.json").read_text())
        report["context"] = "wrong engine"
        self.gate(report, 2)
        report["workloads"] = {}
        self.gate(report, 2)
        duplicate = self.work / "duplicate.json"
        duplicate.write_text('{"context": "a", "context": "b"}')
        self.cli("check_performance.py", PROJECT / "budgets.example.json", duplicate, code=2)

    def test_export_reconciliation(self):
        src, dst = self.work / "left", self.work / "right"
        src.write_text('["a","private"]\n["b",null]\n["d","10.00"]\n')
        dst.write_bytes(src.read_bytes())
        self.cli("compare_exports.py", src, dst)
        dst.write_text('["b",""]\n["c","private"]\n["d","10.00"]\n')
        result = self.cli("compare_exports.py", src, dst, code=1)
        self.assertEqual(json.loads(result.stdout),
                         dict(equal=1, source_only=1, target_only=1, changed=1))
        self.assertNotIn("private", result.stdout + result.stderr)
        for invalid in ('["a","x"]\n["a","y"]', '["z","x"]\n["a","y"]',
                        '["a",0.01]', '["a","b","c"]', 'invalid'):
            dst.write_text(invalid)
            self.cli("compare_exports.py", src, dst, code=2)
        self.cli("compare_exports.py", src, src, code=2)

    def test_sqlite_diagnostics(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE orders(order_id INTEGER PRIMARY KEY, tenant_id INTEGER)")
        text = (ROOT / "references/adv-diagnostics.md").read_text()
        snippets = re.findall(r"```sql\n(.*?)```", text.split("## SQLite")[1], re.S)
        self.assertTrue(snippets)
        for snippet in snippets:
            db.executescript(snippet)
        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))


    def audit(self, *args, code=0):
        return self.cli("audit_schema.py", *args, code=code)

    def snapshot(self, engine, **changes):
        data = json.loads((FIXTURES / f"snapshot_{engine}.json").read_text())
        data.update(changes)
        path = self.work / f"{engine}.json"
        path.write_text(json.dumps(data))
        return path, data

    def test_audit_finds_planted_defects(self):
        for engine in ("postgresql", "mysql"):
            result = self.audit("findings", FIXTURES / f"snapshot_{engine}.json", "--format", "json")
            report = json.loads(result.stdout)
            missing, clean, _ = problems(report["findings"], engine)
            self.assertEqual((missing, clean), ([], []), engine)
            for finding in report["findings"]:
                self.assertTrue(finding["why"] and finding["fix"] and finding["detail"])
        text = self.audit("findings", FIXTURES / "snapshot_mysql.json").stdout
        self.assertIn("Column statistics: none in the snapshot", text)
        self.assertIn("Index usage: no counters", text)

    def test_audit_unused_index_needs_a_long_primary_window(self):
        for changes, severity in (({"stats_since": "2026-10-01T00:00:00Z"}, "low"),
                                  ({"stats_since": "2026-10-01T00:00:00Z", "in_recovery": True}, "info"),
                                  ({}, "info")):
            path, _ = self.snapshot("postgresql", **changes)
            report = json.loads(self.audit("findings", path, "--format", "json").stdout)
            unused = [f for f in report["findings"] if f["rule"] == "unused-index"]
            self.assertTrue(unused)
            self.assertEqual({f["severity"] for f in unused}, {severity})

    def test_audit_filters_and_exit_codes(self):
        snapshot = FIXTURES / "snapshot_postgresql.json"
        self.audit("findings", snapshot, "--fail-on", "critical", code=1)
        self.audit("findings", snapshot, "--fail-on", "critical", "--tables", "shop.categories")
        report = json.loads(self.audit("findings", snapshot, "--format", "json", "--tables", "orders").stdout)
        self.assertTrue(report["findings"])
        self.assertTrue(all("shop.orders" in f["tables"] for f in report["findings"]))
        high = json.loads(self.audit("findings", snapshot, "--format", "json", "--min-severity", "high").stdout)
        self.assertEqual({f["severity"] for f in high["findings"]}, {"critical", "high"})
        self.audit("findings", snapshot, "--tables", "missing_table", code=2)
        path, data = self.snapshot("postgresql")
        data["columns"].append(dict(data["columns"][0], table="ghost"))
        path.write_text(json.dumps(data))
        self.audit("findings", path, code=2)
        path.write_text(json.dumps({"format": "other"}))
        self.audit("findings", path, code=2)

    def test_audit_digest_and_groups(self):
        snapshot = FIXTURES / "snapshot_postgresql.json"
        digest = self.audit("digest", snapshot, "--tables", "shop.orders").stdout
        self.assertIn("  id bigint PK", digest)
        self.assertIn("coupon_id integer -> shop.coupons(id) inferred, no FK", digest)
        self.assertIn("index orders_status_idx (status)", digest)
        groups = json.loads(self.audit("groups", snapshot, "--max-tables", "4", "--format", "json").stdout)
        tables = [t for g in groups for t in g["tables"]]
        self.assertEqual(sorted(tables), sorted(set(tables)))
        self.assertEqual(len(tables), len(json.loads(snapshot.read_text())["tables"]))
        for group in groups:
            self.assertLessEqual(len(group["tables"]), 4)
            self.assertFalse(set(group["boundary"]) & set(group["tables"]))

    def test_snapshots_select_no_row_values(self):
        for name in ("snapshot_postgresql.sql", "snapshot_mysql.sql"):
            code = re.sub(r"--[^\n]*", "", (ROOT / "assets/audit" / name).read_text()).lower()
            for token in ("most_common", "histogram", "column_statistics"):
                self.assertNotIn(token, code, name)
        for engine in ("postgresql", "mysql"):
            data = json.loads((FIXTURES / f"snapshot_{engine}.json").read_text())
            self.assertTrue(all("last_value" not in s for s in data["sequences"]))

    def test_mongodb_audit(self):
        snapshot = FIXTURES / "snapshot_mongodb.json"
        self.assertNotIn("CANARY", snapshot.read_text())
        report = json.loads(self.audit("findings", snapshot, "--format", "json").stdout)
        missing, clean, _ = problems(report["findings"], "mongodb-sharded")
        self.assertEqual((missing, clean), ([], []))
        self.assertIn("sampled documents", self.audit("findings", snapshot).stdout)
        digest = self.audit("digest", snapshot, "--tables", "orders,events").stdout
        self.assertIn("customer_id string always set -> shop.customers(_id) inferred", digest)
        self.assertIn("sharded on (created_at)", digest)
        # Partial, sparse and collated indexes on the same key are not duplicates. An exact copy is.
        self.assertFalse([f for f in report["findings"] if f["rule"] == "duplicate-index"])
        path, data = self.snapshot("mongodb")
        original = next(i for i in data["indexes"] if i["name"] == "customer_a")
        data["indexes"].append(dict(original, name="customer_copy"))
        for index in data["indexes"]:
            index["stats_since"] = "2026-10-01T00:00:00Z"
        path.write_text(json.dumps(data))
        found = json.loads(self.audit("findings", path, "--format", "json").stdout)["findings"]
        self.assertEqual([f["object"] for f in found if f["rule"] == "duplicate-index"], ["shop.orders.customer_copy"])
        unused = [f for f in found if f["rule"] == "unused-index"]
        self.assertEqual({f["severity"] for f in unused}, {"low"})
        self.assertFalse({"shop.events.created_at_1", "shop.sessions.seen_at_1"} & {f["object"] for f in unused})

    def test_mongodb_hidden_index_does_not_replace_a_visible_one(self):
        path, data = self.snapshot("mongodb")
        next(i for i in data["indexes"] if i["name"] == "status_1_placed_date_-1")["visible"] = False
        path.write_text(json.dumps(data))
        found = json.loads(self.audit("findings", path, "--format", "json").stdout)["findings"]
        self.assertFalse([f for f in found if f["rule"] == "redundant-index"])

    def test_plan_verdicts_on_recorded_explains(self):
        files = sorted((ROOT / "tests/fixtures/plans").glob("mongodb*-*.json"))
        self.assertEqual(len(files), 6)
        for file in files:
            self.assertNotIn("CANARY", file.read_text())
            topology = "sharded" if "sharded" in file.name else "standalone"
            self.assertEqual(verdicts(json.loads(file.read_text()), topology), {}, file.name)

    def plans(self, code, rule=None, edit=None, query="tenant_feed"):
        report = json.loads((ROOT / "tests/fixtures/plans/mongodb-8.0.json").read_text())
        plan = report["plans"][query]
        if edit:
            edit(plan)
        policy, candidate = self.work / "plans.json", self.work / "plans-report.json"
        policy.write_text(json.dumps({"context": report["context"], "queries": {
            query: rule or {"max_docs_per_result": 1}}}))
        candidate.write_text(json.dumps({"context": report["context"], "plans": {query: plan}}))
        return self.cli("check_plans.py", policy, candidate, code=code)

    def test_plan_gate_rules_and_evidence(self):
        self.plans(0)
        self.assertIn("expected other", self.plans(1, {"max_docs_per_result": 1, "index": "other"}).stderr)
        self.assertIn("examined", self.plans(1, {"max_docs_per_result": 0}).stderr)
        self.plans(1, {"max_docs_per_result": 1, "min_results": 51})
        self.plans(1, {"max_docs_per_result": 1000}, query="collection_scan")
        self.plans(0, {"max_docs_per_result": 1000, "allow": ["collection_scan"]}, query="collection_scan")
        for rule in ({"index": "x"}, {"max_docs_per_result": -1}, {"max_docs_per_result": 1, "allow": ["all"]},
                     {"max_docs_per_result": 1, "typo": 1}, {"max_docs_per_result": 1, "max_shards": 1}):
            self.plans(2, rule)
        self.plans(2, edit=lambda p: p.pop("executionStats"))
        self.plans(2, edit=lambda p: p["executionStats"].update(executionSuccess=False))
        self.plans(2, edit=lambda p: p["queryPlanner"].update(winningPlan={"stage": "NEW_STAGE"}))
        self.plans(0, edit=lambda p: p["executionStats"].update(totalDocsExamined={"$numberLong": "50"}))

    def test_unenforced_constraints_do_not_suggest_validate(self):
        snapshot = json.loads((ROOT / "tests/fixtures/audit/snapshot_postgresql.json").read_text())
        for con in snapshot["constraints"]:
            if con["name"] in ("order_items_product_fk", "order_items_quantity_check"):
                con.update(enforced=False, validated=False)
        path = self.work / "unenforced.json"
        path.write_text(json.dumps(snapshot))
        found = [(f["rule"], f["object"]) for f in
                 json.loads(self.cli("audit_schema.py", "findings", path, "--format", "json", code=0).stdout)["findings"]]
        self.assertIn(("constraint-not-enforced", "shop.order_items.order_items_product_fk"), found)
        self.assertIn(("constraint-not-enforced", "shop.order_items.order_items_quantity_check"), found)
        self.assertNotIn("fk-not-validated", [rule for rule, _ in found])

    def test_recorded_queries(self):
        reports = sorted((ROOT / "tests/fixtures/plans").glob("recorded-*.json"))
        self.assertEqual(len(reports), 3)
        for path in reports:
            self.assertNotIn("CANARY", path.read_text())
            self.assertEqual(unexpected(read(path)), ([], []), path.name)

        report, policy = json.loads(reports[1].read_text()), self.work / "recorded.json"
        entry = next(s for s in report["recorded"]["shapes"] if s["shape"].startswith("orders.count"))
        good = next(s for s in report["recorded"]["shapes"] if s["shape"].startswith("orders.countDocuments")
                    or s["shape"].startswith('orders.find {"t":"?","s":"?"}'))
        rules = {"max_docs_per_result": 10, "ignore_below_docs": 100, "allow": {}}
        candidate = self.work / "recorded-report.json"

        def run(shapes, code, **changes):
            policy.write_text(json.dumps({**rules, **changes}))
            candidate.write_text(json.dumps({"recorded": {"operations": 1, "shapes": shapes}}))
            return self.cli("check_plans.py", policy, candidate, code=code)

        run([good], 0)
        allowed = {shape_id(entry["shape"]): {"kinds": ["collection_scan"], "reason": "250 rows"}}
        self.assertIn(shape_id(entry["shape"]), run([entry], 1).stderr)
        run([entry], 0, allow=allowed)
        self.assertIn("matches no recorded query", run([good], 0, allow=allowed).stderr)
        run([entry], 2, allow={shape_id(entry["shape"]): {"kinds": ["collection_scan"], "reason": " "}})
        run([], 2)
        run([{"shape": "x"}], 2)
        policy.write_text(json.dumps({"context": "c", "queries": {}}))
        self.cli("check_plans.py", policy, candidate, code=2)

        # Existing failures are accepted once. New ones, overlong commands and a filled list are not.
        run([good, entry], 1)
        self.cli("check_plans.py", policy, candidate, "--accept-existing", code=0)
        accepted = json.loads(policy.read_text())["allow"]
        self.assertEqual(set(accepted), {shape_id(entry["shape"])})
        run([good, entry], 0, allow=accepted)
        run([{**entry, "shape": "orders.find {\"other\":\"?\"}"}], 1, allow=accepted)
        run([entry], 1, allow={})
        self.cli("check_plans.py", policy, candidate, "--accept-existing", code=0)
        self.cli("check_plans.py", policy, candidate, "--accept-existing", code=2)
        run([{**entry, "shape": "orders.(command too long for the profiler)"}], 1)
        self.cli("check_plans.py", policy, candidate, "--accept-existing", code=0)
        self.assertEqual(json.loads(policy.read_text())["allow"], {})

    def test_recorded_sql(self):
        reports = sorted((ROOT / "tests/fixtures/plans").glob("sql-*.json"))
        self.assertEqual(len(reports), 4)
        for path in reports:
            self.assertNotIn("canary", path.read_text().lower())
            self.assertEqual(wrong_verdicts(read(path)), [], path.name)

        policy, candidate = self.work / "recorded-sql.json", self.work / "report.json"
        rules = json.loads((PROJECT / "recorded-sql.example.json").read_text())
        clean = {"shape": "SELECT ?", "calls": 1, "scan": [], "sort": [], "examined": [[99, 0]], "unread": [], "unjudged": []}

        def run(code, allow=None, **changes):
            policy.write_text(json.dumps({**rules, "allow": allow or {}}))
            candidate.write_text(json.dumps({"recorded": {"engine": "mysql", "operations": 1, "shapes": [{**clean, **changes}]}}))
            return self.cli("check_plans.py", policy, candidate, code=code)

        run(0)
        self.assertIn("examined 100 rows", run(1, examined=[[100, 0]]).stderr)
        self.assertIn("reads all of t", run(1, scan=["t"]).stderr)
        run(1, unread=["gone"])
        self.assertIn("not checked", run(0, unjudged=["procedure"]).stderr)
        key = shape_id("SELECT ?")
        run(0, {key: {"kinds": ["full_scan"], "reason": "3 rows"}}, scan=["t"])
        run(1, {key: {"kinds": ["full_scan"], "reason": "3 rows"}}, scan=["t"], sort=[[9, 1]])
        run(2, {key: {"kinds": ["collection_scan"], "reason": "MongoDB kind"}}, scan=["t"])
        run(1, scan=["t"])
        self.cli("check_plans.py", policy, candidate, "--accept-existing", code=0)
        self.assertEqual(json.loads(policy.read_text())["allow"][key]["kinds"], ["full_scan"])
        policy.write_text((PROJECT / "recorded.example.json").read_text())
        self.cli("check_plans.py", policy, candidate, code=2)

    def test_sql_shapes_hide_values(self):
        for engine, sql, shape in (
            ("postgresql", """SELECT "a1" FROM t1 WHERE x = 'it''s' AND y IN ($1, $2) -- secret""", 'SELECT "a1" FROM t1 WHERE x = ? AND y IN (?)'),
            ("postgresql", "SELECT E'a\\'b', $q$ secret $q$, 1.5e3;", "SELECT ?, ?, ?"),
            ("mysql", """SELECT `a1` FROM t WHERE x = "se'cret" AND y = 'a\\'b' # secret""", "SELECT `a1` FROM t WHERE x = ? AND y = ?"),
            ("mysql", "INSERT INTO t VALUES (1,'a'),\n (2, 'b')", "INSERT INTO t VALUES (?)"),
        ):
            self.assertEqual(shape_of(sql, engine), shape)

    def test_garbled_or_partial_sql_log_is_rejected(self):
        plan = '\t{\n\t  "Query Text": "SELECT 1",\n\t  "Plan": {"Node Type": "Result"}\n\t}'
        head = "[dba app] LOG:  duration: 0.1 ms  plan:"
        start, stop = "[dba app] LOG:  dba-record-start x", "[dba app] LOG:  dba-record-stop x"
        server = PostgreSQL(None)
        server.settings, server.stop = lambda: server.SETTINGS, lambda: None
        server.mark, server.catalogs = lambda word: "dba-record-stop x", lambda: {}
        self.assertEqual(server.report(lambda: "\n".join([start, head, plan, stop])).operations, 0)
        for lines in ([head, plan, stop], [start, head, "\t{", head, plan, stop], [start, "xx" + head, plan, stop],
                      [start, head, "\t{ oops", "\t}", stop], [start, head, "\t{", stop]):
            with self.assertRaisesRegex(ValueError, "incomplete recording"):
                server.report(lambda: "\n".join(lines))

    def test_evals_are_well_formed(self):
        evals = json.loads((ROOT / "evals/evals.json").read_text())
        self.assertEqual(evals["skill_name"], "dba")
        ids = [e["id"] for e in evals["evals"]]
        self.assertEqual(len(ids), len(set(ids)))
        for case in evals["evals"]:
            self.assertTrue(case["prompt"] and case["expectations"])
            for file in case["files"]:
                self.assertTrue((ROOT / file).is_file(), file)


if __name__ == "__main__":
    unittest.main()
