"""Code audit 2026-12: findings with their regression tests."""
import time
from datetime import datetime, timedelta

from test_app import BaseCase

from assetlotse import sessions, twofa
from assetlotse.models import UserSession, db, set_setting


class SessionAudit(BaseCase):
    """Code audit 2026-12: server-side sessions."""
    def setUp(self):
        super().setUp()
        from flask import g
        self.app.url_value_preprocessor(lambda endpoint, values: g.pop("_login_user", None))

    def copy(self, source, *names):
        other = self.app.test_client()
        for name in names:
            cookie = source.get_cookie(name)
            if cookie is not None:
                other.set_cookie(name, cookie.value)
        return other

    @staticmethod
    def signed_in(client) -> bool:
        return client.get("/").status_code == 200

    # F1 ---------------------------------------------------------------------------------------------
    def test_stepup_leaves_old_session_alive_after_logout(self):
        """The step-up (confirming the second factor later) calls login_user() again: the new session must replace
        the old one of this browser, so "Sign out" also ends a copy taken before."""
        set_setting("mfa_internal", "skip")       # signed in internally without the second factor
        set_setting("internal_networks", "127.0.0.0/8")
        u = self.make_user("anna")
        secret = twofa.new_totp_secret() if hasattr(twofa, "new_totp_secret") else "JBSWY3DPEHPK3PXP"
        u.totp_secret = twofa.encrypt(secret)
        u.totp_enabled = True
        db.session.commit()
        a = self.app.test_client()
        r = a.post("/login", data={"username": "anna", "password": "geheim123"})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("/login/2fa", r.headers["Location"])
        thief = self.copy(a, "session")                       # copy taken before the step-up
        self.assertTrue(self.signed_in(thief))
        r = a.post("/profil/sicherheit/bestaetigen", data={})
        self.assertIn("/login/2fa", r.headers["Location"])
        r = a.post("/login/2fa", data={"code": twofa.totp_now(secret)})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(UserSession.query.count(), 1)        # replaced, not added
        a.post("/logout")
        self.assertFalse(self.signed_in(a))
        self.assertFalse(self.signed_in(thief), "a copy taken before the step-up outlives sign-out")

    # F2 ---------------------------------------------------------------------------------------------
    def test_remember_cookie_bypasses_admin_idle_limit(self):
        """Inactivity limit for administrators 0.25 h, session unused for 2 h: the "stay signed in" cookie alone
        must not sign in again (it used to, and restarted the inactivity clock)."""
        set_setting("session_idle_hours", "12")
        set_setting("session_idle_hours_admin", "0.25")
        db.session.commit()
        admin = self.make_user("chef", role="admin")
        a = self.app.test_client()
        a.post("/login", data={"username": "chef", "password": "geheim123", "remember": "1"})
        self.assertIsNotNone(a.get_cookie("remember_token"))
        row = UserSession.query.one()
        row.last_seen = datetime.now() - timedelta(hours=2)
        db.session.commit()
        self.assertEqual(sessions.count(admin), 0)            # ended according to count()
        # only the remember cookie (session cookie deleted):
        thief = self.copy(a, "remember_token")
        r = thief.get("/", follow_redirects=True)
        self.assertIn("nach längerer Inaktivität automatisch abgemeldet", r.get_data(as_text=True))
        self.assertFalse(self.signed_in(thief), "the remember cookie bypasses the admin inactivity limit")
        self.assertEqual(UserSession.query.count(), 0)          # the session is ended on the server

    def test_a_recent_session_survives_the_remember_cookie_path(self):
        set_setting("session_idle_hours_admin", "0.25")
        db.session.commit()
        self.make_user("chef", role="admin")
        a = self.app.test_client()
        a.post("/login", data={"username": "chef", "password": "geheim123", "remember": "1"})
        row = UserSession.query.one()
        row.last_seen = datetime.now() - timedelta(minutes=10)   # within the limit
        db.session.commit()
        self.assertTrue(self.signed_in(self.copy(a, "remember_token")))


import logging  # noqa: E402
import unittest  # noqa: E402

import test_backup  # noqa: E402  (module import: pytest must not collect its tests here again)

from assetlotse import applog, backup, diagnose  # noqa: E402


class BackupAudit(unittest.TestCase):
    """Code audit 2026-12: backups (same setup as test_backup, without running its tests again)."""
    setUp = test_backup.BackupTests.setUp
    tearDown = test_backup.BackupTests.tearDown
    login = test_backup.BackupTests.login

    def test_switching_daily_backups_on_keeps_the_manual_history(self):
        set_setting("backup_enabled", "0")
        set_setting("backup_keep", "10")
        db.session.commit()
        now = datetime.now()
        for m in range(8):                       # a backup by hand every month – the only backups so far
            backup.create_backup("-manuell", now - timedelta(days=30 * m + 1))
        self.login("admin")
        self.c.post("/admin/datensicherung", data={"backup_enabled": "1", "backup_keep": "10", "backup_hour": "2"})
        self.assertEqual(len(backup.list_backups()), 8)
        # once there are enough daily backups, the manual ones age out as usual
        for d in range(10):
            backup.create_backup("", now - timedelta(hours=d * 24 + 1), rotate_after=False)
        backup.rotate()
        names = [i["name"] for i in backup.list_backups()]
        self.assertEqual(sum("manuell" in n for n in names), 1)     # only the one younger than 30 days

    def test_manual_backups_stand_in_only_right_after_switching_on(self):
        set_setting("backup_enabled", "1")
        set_setting("backup_keep", "10")
        set_setting("backup_enabled_since", (datetime.now() - timedelta(days=11)).isoformat())
        db.session.commit()
        now = datetime.now()
        for m in range(4):                       # no daily backups (e.g. the scheduler is off): the 30 days apply
            backup.create_backup("-manuell", now - timedelta(days=20 * m + 1), rotate_after=False)
        backup.rotate()
        self.assertEqual(sum("manuell" in i["name"] for i in backup.list_backups()), 2)

    def test_restore_does_not_revive_a_signed_out_session(self):
        from flask import g
        self.app.url_value_preprocessor(lambda endpoint, values: g.pop("_login_user", None))
        c = self.app.test_client()
        c.post("/login", data={"username": "leser", "password": "geheim12345"})
        stolen = c.get_cookie("session").value
        p = backup.create_backup("-manuell", datetime.now())
        c.post("/logout")
        backup.restore_backup(p.name)
        db.session.remove()
        self.assertEqual(UserSession.query.count(), 0)
        thief = self.app.test_client()
        thief.set_cookie("session", stolen)
        self.assertNotEqual(thief.get("/").status_code, 200)


class LogMarkAudit(unittest.TestCase):
    def test_names_of_kept_roles_are_marked_for_the_diagnostic_package(self):
        from assetlotse import ad_cache
        src = open(ad_cache.__file__, encoding="utf-8").read()
        self.assertIn('personal(", ".join(stats["roles_kept"]))', src)
        fmt = applog._MarkingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        rec = logging.LogRecord("assetlotse.ad_cache", logging.WARNING, __file__, 1,
                                "AD sync: downgrade of %s not applied (%s) – check the AD rules",
                                (applog.personal("erika.example, jdoe"), "many at once"), None)
        out = diagnose._scrub_log_line(diagnose.Anonymizer(diagnose.program_words()), fmt.format(rec))
        self.assertNotIn("erika.example", out)


from datetime import date  # noqa: E402

import test_mail  # noqa: E402
from test_app import BaseCase as _Base  # noqa: E402

from assetlotse import mailer  # noqa: E402
from assetlotse.models import Asset, Group, MailLog  # noqa: E402


class ReminderAfterExtension(test_mail.MailBase):
    """Code audit 2026-12: reminders and overdue notices belong to one due date."""

    def test_new_reminder_before_the_extended_due_date(self):
        today = date.today()
        loan = self.loan(self.lena, self.asset(), today + timedelta(days=1))
        mailer.run_notifications(today)
        self.assertEqual(len(self.smtp.messages), 1)
        # two weeks later: extended by 14 days, the new due date is tomorrow again
        MailLog.query.update({"created_at": datetime.now() - timedelta(days=14)})
        loan.due_at = today + timedelta(days=1)
        db.session.commit()
        mailer.run_notifications(today)
        self.assertEqual(len(self.smtp.messages), 2)
        mailer.run_notifications(today)                   # but only once per due date
        self.assertEqual(len(self.smtp.messages), 2)

    def test_overdue_notices_start_anew_after_an_extension(self):
        set_setting("mail_overdue_max", "1")
        db.session.commit()
        today = date.today()
        loan = self.loan(self.lena, self.asset(), today - timedelta(days=2))
        mailer.run_notifications(today)
        self.assertEqual(len(self.smtp.messages), 1)
        MailLog.query.update({"created_at": datetime.now() - timedelta(days=1)})
        loan.due_at = today + timedelta(days=12)          # extended, later overdue again
        db.session.commit()
        mailer.run_notifications(loan.due_at + timedelta(days=1))
        self.assertEqual(len(self.smtp.messages), 2)


class NoLendingShownAsAvailable(_Base):
    """Code audit 2026-12: "No lending" items are not offered as available anywhere."""

    def setUp(self):
        super().setUp()
        self.make_user("admin", "admin")
        g = Group(name="Fixed", no_lending=True)
        db.session.add(g)
        db.session.add(Asset(name="Projector room 1", quantity=1, group=g))
        db.session.commit()
        self.login("admin")

    def test_csv(self):
        csv = self.c.get("/gegenstaende/export.csv").get_data(as_text=True)
        row = next(line for line in csv.splitlines() if "Projector room 1" in line)
        self.assertEqual(row.split(";")[10], "0")

    def test_suggestion(self):
        item = self.c.get("/vorschlaege?q=Projector").get_json()["items"][0]
        self.assertEqual(item["available"], 0)
        self.assertIs(item["lendable"], False)

    def test_detail_page(self):
        a = Asset.query.one()
        html = self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True)
        self.assertIn('<div class="num">0</div>', html)


import datetime as dt  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ci  # noqa: E402


class TrivyGraceAudit(unittest.TestCase):
    """Code audit 2026-12: the automatic exception must not start again when older releases are unknown."""
    REPORT = {"Results": [{"Target": "debian", "Class": "os-pkgs", "Vulnerabilities": [
        {"VulnerabilityID": "CVE-NEW", "PkgName": "adduser", "InstalledVersion": "3.152"}]}]}

    def releases(self, n, today):
        v = ci.published_versions("adduser 3.152\n", "")
        return [{"tag": f"v1.{i}", "date": today - dt.timedelta(days=i), "versions": v} for i in range(n)]

    def test_every_release_read_has_the_version_but_older_ones_are_unknown(self):
        today = dt.date(2026, 12, 4)
        rel = self.releases(30, today)                          # 30 releases, all with the same version
        self.assertEqual(len(ci.trivy_grace(self.REPORT, rel, today)[1]), 1)                   # complete list
        self.assertEqual(ci.trivy_grace(self.REPORT, rel, today, complete=False)[1], [])       # cut short: strict

    def test_a_gap_in_the_saved_releases_means_incomplete(self):
        import tempfile
        today = dt.date.today()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for n in range(2):
                d = folder / str(n)
                d.mkdir()
                (d / "tag").write_text(f"v1.{n}")
                (d / "date").write_text((today - dt.timedelta(days=n)).isoformat())
                (d / "debian-packages.lock").write_text("adduser 3.152\n")
                (d / "requirements.txt").write_text("")
            self.assertTrue(ci.load_releases(folder, "amd64")[1])
            (folder / "1" / "requirements.txt").unlink()        # an older release could not be read
            rel, complete = ci.load_releases(folder, "amd64")
            self.assertEqual((len(rel), complete), (1, False))
            self.assertEqual(ci.trivy_grace(self.REPORT, rel, today, complete=complete)[1], [])
            (folder / "1" / "requirements.txt").write_text("")
            (folder / "incomplete").write_text("")              # the workflow stopped reading early
            self.assertFalse(ci.load_releases(folder, "amd64")[1])

    def test_workflow_reads_all_releases_and_marks_a_gap(self):
        wf = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "docker.yml").read_text()
        self.assertIn('gh api --paginate "repos/${GITHUB_REPOSITORY}/releases?per_page=100"', wf)
        self.assertIn(': > "$d/incomplete"', wf)
        self.assertIn("':(exclude)docs/manual' ':(exclude).zap'", wf)


class UsabilityAudit(_Base):
    """Code audit 2026-12: operation."""

    def test_user_form_keeps_the_input_after_an_error(self):
        self.make_user("admin", "admin")
        self.make_user("anna")
        g = Group(name="IT")
        db.session.add(g)
        db.session.commit()
        self.login("admin")
        html = self.c.post("/admin/benutzer/neu", data={
            "username": "anna", "display_name": "Anna Example", "email": "anna@example.org", "role": "manager",
            "password": "geheim-12345", "groups": str(g.id), "active": "1"}).get_data(as_text=True)
        self.assertIn("bereits vergeben", html)
        self.assertIn('value="Anna Example"', html)
        self.assertIn('value="anna@example.org"', html)
        self.assertRegex(html, r'<option value="manager"\s+selected')
        self.assertRegex(html, rf'name="groups" value="{g.id}"\s+checked')

    def test_group_form_keeps_the_input_after_an_error(self):
        self.make_user("admin", "admin")
        db.session.add(Group(name="IT"))
        db.session.commit()
        self.login("admin")
        html = self.c.post("/admin/gruppen/neu", data={"name": "it", "description": "Laptops and more",
                                                       "no_lending": "1"}).get_data(as_text=True)
        self.assertIn('value="Laptops and more"', html)
        self.assertRegex(html, r'name="no_lending" value="1"\s+checked')

    def test_password_fields_name_the_minimum_length(self):
        self.make_user("admin", "admin")
        self.login("admin")
        self.assertIn("(mind. 10 Zeichen)", self.c.get("/admin/benutzer/neu").get_data(as_text=True))
        self.assertIn("(mind. 10 Zeichen)", self.c.get("/profil").get_data(as_text=True))

    def test_add_button_has_a_name_on_phones(self):
        self.make_user("admin", "admin")
        self.login("admin")
        self.assertIn('aria-label="Gegenstand anlegen"', self.c.get("/").get_data(as_text=True))

    def test_messages_do_not_cover_the_top_bar(self):
        css = (Path(__file__).resolve().parent.parent / "assetlotse" / "static" / "css" / "app.css").read_text()
        self.assertIn(".flashes { position: fixed; right: 22px; top: 76px;", css)
        self.assertIn(".flashes { left: 16px; right: 16px; max-width: none; top: 70px; }", css)


class CookieAudit(_Base):
    def test_remember_cookie_is_same_site_lax(self):
        self.make_user("anna")
        r = self.c.post("/login", data={"username": "anna", "password": "geheim123", "remember": "1"})
        cookie = next(h for h in r.headers.getlist("Set-Cookie") if h.startswith("remember_token="))
        self.assertIn("SameSite=Lax", cookie)
