"""End-to-end checks. Run with python -B -m unittest -v."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).with_name("site_trace.py")


class PublishChecks(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.site = self.folder / "build"
        self.site.mkdir()

    def put(self, name, text=""):
        p = self.site / name
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(text, encoding="utf-8")
        return p

    def run_cli(self, *options, root=True, code=0):
        cmd = [sys.executable, "-B", "-X", "utf8", str(CLI)]
        if root:
            cmd.append(str(self.site))
        p = subprocess.run(cmd + list(map(str, options)), capture_output=True,
                           encoding="utf-8", cwd=self.folder)
        self.assertEqual(p.returncode, code, p.stdout[:400] + p.stderr[:400])
        return p

    def report(self, *args, **kwargs):
        return json.loads(self.run_cli("--json", *args, **kwargs).stdout)

    def test_case_sensitive_host_and_repair(self):
        self.put("Images/Logo.svg")
        self.put("guide/index.html", '<a name="start"></a><h2 id="check-in">Arrival</h2>')
        self.put("index.html", '<!-- <img src="ghost"> -->\n<img src="images/logo.svg?v=5">\n'
                 '<a href="guide/#checkin">Arrival</a>\n<a href="guide#start">Start</a>\n'
                 '<a href="/guide/">Guide</a>\n<a href="retired.html">Old</a>')
        before = self.report("--mount", "/notes/", code=1)
        self.assertEqual([(i["line"], i["kind"], i["hint"]) for i in before["issues"]],
                         [(2, "case", "/notes/Images/Logo.svg"),
                          (3, "anchor", "#check-in"), (5, "mount", "/notes/guide/"),
                          (6, "missing", "")])
        self.put("index.html", '<img src="Images/Logo.svg?v=5"><a href="guide/#check-in">'
                 'Arrival</a><a href="/notes/guide#start">Guide</a>')
        after = self.report("--mount", "/notes/")
        self.assertEqual((after["local"], len(after["issues"])), (3, 0))

    def test_base_named_anchor_unicode_and_query(self):
        self.put("assets/有 空格.svg")
        self.put("guide/章.html", '<h2 id="房价">Price</h2>')
        self.put("guide/faq.html", '<a href="%E7%AB%A0.html?next=/bad#%E6%88%BF%E4%BB%B7">FAQ</a>'
                 '<base href="/s/guide/"><img src="../assets/有%20空格.svg">')
        self.put("index.html", '<a href="#top"></a><a href="?ref=x#n">N</a>'
                 '<a name="n"></a><a href="guide/faq.html"></a>')
        r = self.report("--mount", "/s")
        self.assertEqual((r["pages"], r["local"], r["issues"]), (3, 5, []))

    def test_no_execution_no_external_requests_srcset(self):
        self.put("a.png")
        self.put("b.png")
        self.put("index.html", '<picture><source srcset="a.png 1x, b.png 2x">'
                 '<img srcset="data:image/png;base64,AAAA 1x, gone.png 2x" src="a.png">'
                 '</picture><script>document.write(\'<img src="never">\')</script>'
                 '<a href="//example.org/x"></a><a href="mailto:hello@example.org"></a>')
        self.put("remote.html", '<base href="https://example.org/"><a href="here"></a>')
        r = self.report(code=1)
        self.assertEqual((r["local"], r["skipped"]), (4, 4))
        self.assertEqual([i["ref"] for i in r["issues"]], ["gone.png"])

    def test_directory_indexes_parent_reference_and_encoded_paths(self):
        self.put("a/b/index.html", '<a href="%2e%2e/">Up</a><a href=".">Here</a>'
                 '<a href="../../not-a-folder.html/">Not a folder</a>'
                 '<img src="..%2fexample.png"><a href="broken%ff#end">Bad encoding</a>')
        self.put("a/index.html")
        self.put("not-a-folder.html")
        r = self.report(code=1)
        self.assertEqual([x["kind"] for x in r["issues"]], ["missing", "url", "url"])

    def test_doubled_slashes_cannot_silently_match_a_different_url(self):
        self.put("media/banner.svg")
        self.put("index.html", '<img src="media//banner.svg"><img src="/media//banner.svg">'
                 '<img src="media/banner.svg?return=https://example.org">')
        r = self.report(code=1)
        self.assertEqual([i["ref"] for i in r["issues"]],
                         ["media//banner.svg", "/media//banner.svg"])
        self.assertTrue(all(i["kind"] == "url" for i in r["issues"]))

    def test_report_has_no_source_html_or_query_and_will_not_overwrite(self):
        self.put("index.html", '<a href="bad&lt;/script&gt;&lt;img?code=private#x">Test</a>')
        out = self.folder / "report.html"
        r = self.report("--html", out, code=1)
        data = out.read_text(encoding="utf-8")
        self.assertNotIn("private", data + str(r))
        self.assertNotIn("bad</script><img", data)
        self.assertIn("bad", data)
        self.assertNotIn(str(self.site), data)
        self.run_cli("--html", out, code=2)
        self.assertEqual(data, out.read_text(encoding="utf-8"))
        self.run_cli("--html", self.site / "new.html", code=2)
        self.assertFalse((self.site / "new.html").exists())

    def test_incomplete_site_does_not_pass(self):
        r = self.report(code=2)
        self.assertTrue(r["gaps"])
        self.put("index.html", '<a href="other.html#x">Missing?</a>')
        self.put("other.html").write_bytes(b"\xff\xfe")
        r = self.report(code=2)
        self.assertEqual((r["pages"], len(r["gaps"]), r["issues"]), (1, 1, []))

    def test_link_to_another_folder_does_not_get_read(self):
        outside = self.folder / "out"
        outside.mkdir()
        (outside / "secret.html").write_text('<img src="NEVER_READ_ME">', encoding="utf-8")
        self.put("index.html", '<a href="link/secret.html">Next</a>')
        try:
            (self.site / "link").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Creating a link isn't enabled on this host")
        r = self.report(code=2)
        self.assertTrue(r["gaps"])
        self.assertNotIn("NEVER_READ_ME", str(r))
        self.assertEqual(r["issues"], [])

    def test_hard_link_is_reported_and_not_parsed(self):
        outside = self.folder / "other.html"
        outside.write_text('<img src="do-not-read">', encoding="utf-8")
        self.put("index.html", '<a href="copy.html">Other</a>')
        os.link(outside, self.site / "copy.html")
        r = self.report(code=2)
        self.assertTrue(r["gaps"])
        self.assertNotIn("do-not-read", str(r))

    def test_demo_uses_real_scanner_and_matches_public_example(self):
        r = self.report("--demo", root=False)
        self.assertEqual([x["kind"] for x in r["issues"]], ["case", "anchor", "mount", "missing"])
        sample = CLI.with_name("index.html").read_text(encoding="utf-8")
        embedded = sample.split('<script type="application/json" id="report">', 1)[1]
        self.assertEqual(json.loads(embedded.split("</script>", 1)[0]), r)


if __name__ == "__main__":
    unittest.main()
