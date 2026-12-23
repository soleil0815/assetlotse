"""2.13.0: record of processing activities (Art. 30 GDPR) – form, live details and print page."""
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("ASSETLOTSE_DATA_DIR", tempfile.mkdtemp(prefix="assetlotse-test-"))

from flask import g  # noqa: E402

from assetlotse import create_app, i18n, privacy_record as record  # noqa: E402
from assetlotse.models import DEFAULT_SETTINGS, User, db, get_setting, set_setting  # noqa: E402

FORM, PRINT = "/admin/datenschutz", "/admin/datenschutz/druck"
HTTPS = {"base_url": "https://localhost"}


class Base(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        set_setting("setup_completed", "1")

        def fresh():          # the pushed app context would keep the user and language of the previous request
            g.pop("_login_user", None)
            g.pop("_assetlotse_locale", None)
        self.app.before_request_funcs.setdefault(None, []).insert(0, fresh)
        for name, role in (("anna", "admin"), ("vera", "manager"), ("mia", "reader")):
            u = User(username=name, display_name=name.title(), role=role, auth_source="local")
            u.set_password("geheim12345")
            db.session.add(u)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def client(self, name="anna"):
        c = self.app.test_client()
        c.post("/login", data={"username": name, "password": "geheim12345"})
        return c

    def form(self, **changes):
        return {**{f.key: "" for f in record.FIELDS}, **changes}

    def everything_on(self):
        for key, value in {"ldap_enabled": "1", "ldap_server": "ldaps://dc1.example.org", "ldap_bind_dn": "CN=svc",
                           "ldap_cache_enabled": "1", "registration_mode": "open", "mail_enabled": "1",
                           "smtp_host": "mail.example.org", "smtp_from": "a@example.org"}.items():
            set_setting(key, value)
        db.session.commit()


class AccessTests(Base):
    def test_admins_only(self):
        for name in ("vera", "mia"):
            c = self.client(name)
            for url in (FORM, PRINT):
                self.assertEqual(c.get(url).status_code, 403, (name, url))
            self.assertEqual(c.post(FORM, data=self.form(record_dpo="X")).status_code, 403)
        self.assertEqual(self.app.test_client().get(PRINT).status_code, 302)
        self.assertEqual(get_setting("record_dpo"), "")

    def test_csrf(self):
        c = self.client()
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.assertEqual(c.post(FORM, data=self.form(record_dpo="X")).status_code, 400)

    def test_linked_in_menu_and_settings(self):
        c = self.client()
        self.assertIn(f'href="{FORM}"', c.get("/").get_data(as_text=True))
        self.assertIn(f'<a href="{FORM}">Verzeichnis', c.get("/admin/einstellungen").get_data(as_text=True))
        self.assertNotIn(FORM, self.client("vera").get("/").get_data(as_text=True))


class FormTests(Base):
    def test_every_field_is_on_the_page_and_in_the_print(self):
        c = self.client()
        html = c.get(FORM).get_data(as_text=True)
        for f in record.FIELDS:
            self.assertIn(f.key, DEFAULT_SETTINGS)
            self.assertEqual(html.count(f'name="{f.key}"'), 1, f.key)
        c.post(FORM, data=self.form(**{f.key: f"Text {f.key}" for f in record.FIELDS}))
        page = c.get(PRINT).get_data(as_text=True)
        for f in record.FIELDS:
            self.assertIn(f">Text {f.key}</p>", page, f.key)

    def test_suggestions_are_marked_until_confirmed(self):
        c = self.client()
        self.assertEqual(c.get(FORM).get_data(as_text=True).count("Vorschlag – bitte prüfen"), 3)
        page = c.get(PRINT).get_data(as_text=True)
        self.assertEqual(page.count("Vorschlag des Programms"), 3)
        self.assertIn("Art. 6 Abs. 1 lit. b DSGVO", page)
        # saving something else does not confirm them; a changed text is no longer a suggestion
        suggestions = {f.key: self.suggestion(f) for f in record.FIELDS if f.suggestion}
        data = self.form(**{**suggestions, "record_purposes": "Nur Laptops", "record_checked_shown": "1"})
        c.post(FORM, data=data)
        page = c.get(PRINT).get_data(as_text=True)
        self.assertEqual(page.count("Vorschlag des Programms"), 2)
        self.assertIn("Nur Laptops", page)
        self.assertIn("Vorschläge für Rechtsgrundlage, Datenschutz-Folgenabschätzung", c.get(FORM).get_data(as_text=True))
        # an unchanged suggestion follows the language of the page
        user = User.query.filter_by(username="anna").one()
        user.language = "en"
        db.session.commit()
        page = c.get(PRINT).get_data(as_text=True)
        self.assertIn("Art. 6(1)(b) GDPR", page)
        self.assertEqual(page.count("Suggestion by the program"), 2)
        user.language = "de"
        db.session.commit()
        c.post(FORM, data={**data, "record_checked": "1"})
        self.assertNotIn("Vorschlag des Programms", c.get(PRINT).get_data(as_text=True))
        self.assertNotIn("Vorschlag – bitte prüfen", c.get(FORM).get_data(as_text=True))
        with self.app.test_request_context(), i18n.force_locale("en"):     # shown and saved in the other language
            before = record.updated_at()
            same = {**record.values(), "record_checked_shown": "1", "record_checked": "1"}
            self.assertFalse(record.save(same, datetime(2030, 1, 1)))
            self.assertEqual(record.updated_at(), before)
        c.post(FORM, data=data)                                  # tick removed again
        self.assertEqual(get_setting("record_dpia"), record.SUGGESTED)   # stays marked if a later version rewords it
        self.assertEqual(get_setting("record_checked"), "0")

    def suggestion(self, field):
        with i18n.force_locale("de"):
            return field.suggestion()

    def test_saved_empty_field_stays_empty_and_missing_fields_are_kept(self):
        c = self.client()
        c.post(FORM, data=self.form(record_dpo="Frau Beispiel"))
        self.assertNotIn("Art. 6 Abs. 1 lit. b DSGVO", c.get(PRINT).get_data(as_text=True))   # a blank line
        c.post(FORM, data={"record_number": "7"})
        self.assertEqual((get_setting("record_dpo"), get_setting("record_number")), ("Frau Beispiel", "7"))

    def test_line_breaks_length_and_escaping(self):
        c = self.client()
        c.post(FORM, data=self.form(record_controller=" Institut\r\nStraße 1 \r\n", record_number=" 4 \n 7 ",
                                    record_dpo="<script>alert(1)</script>", record_notes="x\r\n" * 3000,
                                    record_since="y" * 300))
        self.assertEqual(get_setting("record_controller"), "Institut\nStraße 1")
        self.assertEqual(get_setting("record_number"), "4 7")
        self.assertEqual(len(get_setting("record_notes")), record.LONG)
        self.assertEqual(len(get_setting("record_since")), record.SHORT)
        for url in (FORM, PRINT):
            self.assertNotIn("<script>alert(1)", c.get(url).get_data(as_text=True))

    def test_date_changes_only_with_the_content(self):
        with self.app.test_request_context():
            self.assertTrue(record.save(self.form(record_dpo="A"), datetime(2026, 1, 1)))
            self.assertFalse(record.save(self.form(record_dpo="A"), datetime(2026, 2, 1)))
            self.assertEqual(record.updated_at(), datetime(2026, 1, 1))
            self.assertTrue(record.save(self.form(record_dpo="B"), datetime(2026, 3, 1)))
            self.assertEqual(record.updated_at(), datetime(2026, 3, 1))

    def test_save_and_print_goes_to_the_print_page(self):
        c = self.client()
        r = c.post(FORM, data=self.form(record_dpo="Frau Beispiel", action="print"))
        self.assertTrue(r.headers["Location"].endswith(PRINT))
        self.assertIn("Frau Beispiel", c.get(PRINT).get_data(as_text=True))

    def test_open_points(self):
        c = self.client()
        html = c.get(FORM).get_data(as_text=True)
        self.assertIn("„Datenschutzbeauftragte/r“ ist noch leer", html)
        self.assertIn('href="#record-dpo"', html)
        self.assertIn('id="record-dpo"', html)
        self.assertIn("ohne HTTPS geöffnet", html)
        self.assertNotIn("Bevor Sie es weitergeben", c.get(PRINT).get_data(as_text=True))
        with self.app.test_request_context():
            record.save(self.form(**{f.key: "x" for f in record.FIELDS}))
            set_setting("privacy_url", "https://example.org/p")
            set_setting("mfa_policy", "admins")
            with mock.patch("assetlotse.backup.supported", return_value=False):
                self.assertEqual([p.anchor for p in record.open_points(True)], ["record-measures"])   # who backs up?
            with mock.patch("assetlotse.backup.supported", return_value=True):
                self.assertEqual(record.open_points(True), [])
            set_setting("retention_months", "0")
            self.everything_on()
            set_setting("smtp_security", "none")
            set_setting("ldap_server", "ldap://dc1.example.org")
            with mock.patch("assetlotse.backup.supported", return_value=True):
                set_setting("backup_enabled", "0")
                self.assertEqual([p.endpoint for p in record.open_points(True)],
                                 ["admin.settings", "admin.email", "admin.ldap", "admin.backups"])
            for p in record.open_points(False):     # every link leads somewhere
                if p.endpoint:
                    self.assertIn(p.endpoint, self.app.view_functions)


class LiveDetailsTests(Base):
    def texts(self, https=True):
        with self.app.test_request_context(), i18n.force_locale("de"):
            c = record.context(https)
        return " | ".join([f"{r.title}: {r.data} {r.deletion}" for r in c["data_rows"]] + c["subjects"] + c["recipients"]
                          + c["transfers"] + c["rights"] + [f"{a}: {b}" for a, b in c["measures"]])

    def test_every_table_with_personal_data_is_described(self):
        """A new table needs a decision: described in data_rows() – or listed here because it holds none."""
        self.everything_on()
        with self.app.test_request_context():
            described = {t for r in record.data_rows() for t in r.tables}
        self.assertEqual(described | {"groups", "locations", "settings"}, set(db.metadata.tables))

    # Personal text columns (diagnose.COLUMNS) covered by the wording of data_rows(). A new one makes the test below
    # fail: describe it there first, then add it here.
    DESCRIBED = {
        "users": {"username", "display_name", "email", "pending_email", "ldap_dn", "ldap_guid", "password_hash",
                  "totp_secret", "recovery_codes"},
        "directory_people": {"username", "username_key", "display_name", "email"},
        "groups": {"name", "description", "ldap_dn"}, "locations": {"name", "note"},
        "login_attempts": {"key", "username"},
        "assets": {"name", "category", "manufacturer", "model", "serial_number", "inventory_no", "inventory_key",
                   "serial_key", "description", "location", "image_file", "secret"},
        "webauthn_credentials": {"name", "rp_id", "credential_id", "credential_data"}, "loans": {"note"},
        "secret_access": {"asset_label", "user_label"}, "mail_log": {"to_addr", "subject", "error"},
        "user_sessions": {"token_hash"},
    }

    def test_every_personal_column_was_considered(self):
        from assetlotse.diagnose import COLUMNS
        now = {}
        for name, kind in COLUMNS.items():
            if kind not in ("plain", "setting"):
                now.setdefault(name.split(".")[0], set()).add(name.split(".")[1])
        self.assertEqual(now, self.DESCRIBED)

    def test_only_what_is_switched_on(self):
        text = self.texts()
        for word in ("Active Directory", "Mailserver mail", "Selbstregistrierung", "registrieren", "in einem Drittland"):
            self.assertNotIn(word, text)
        self.everything_on()
        text = self.texts()
        for word in ("Personen aus dem Active Directory", "Mailserver mail.example.org", "Selbstregistrierung",
                     "Active-Directory-Server ldaps://dc1.example.org", "Active Directory: verschlüsselt (TLS).",
                     "und der Personen aus dem Active Directory", "in einem Drittland betrieben"):
            self.assertIn(word, text)

    def test_settings_show_up(self):
        self.assertIn("12 Monate nach der Rückgabe", self.texts())
        self.assertIn("Für alle freiwillig", self.texts())
        self.assertIn("für alle nach 12 Stunden", self.texts())
        self.assertIn("GitHub", self.texts())
        for key, value in {"retention_months": "0", "mfa_policy": "managers", "mfa_internal": "skip",
                           "session_idle_hours": "0", "session_idle_hours_admin": "0.5", "update_check": "0",
                           "catalog_visibility": "all", "privacy_url": "https://example.org/p"}.items():
            set_setting(key, value)
        text = self.texts(https=False)
        self.assertIn("Derzeit unbegrenzt", text)
        self.assertIn("Pflicht für Verwalter und Administratoren beim Zugriff von außen; bei der Anmeldung im internen Netz "
                      "wird der zweite Faktor nicht abgefragt.", text)
        self.assertIn("Ohne Aktivität: für Administratoren nach 0,5 Stunden; sonst abgeschaltet.", text)
        self.assertNotIn("GitHub", text)
        self.assertIn("nicht an wen", text)
        self.assertIn("unverschlüsselt aufgerufen (HTTP)", text)
        self.assertIn("https://example.org/p", text)
        set_setting("session_idle_hours_admin", "")
        self.assertIn("Eine Anmeldung, die 14 Tage nicht genutzt wird, verfällt", self.texts())

    def test_backup_periods(self):
        with mock.patch("assetlotse.backup.supported", return_value=True):
            set_setting("backup_keep", "7")
            self.assertIn("Tägliche Sicherungen bleiben etwa 7 Tage", self.texts())
            set_setting("backup_enabled", "0")
            self.assertIn("bleiben die neuesten 7 von Hand", self.texts())
        with mock.patch("assetlotse.backup.supported", return_value=False):      # MySQL, PostgreSQL
            self.assertIn("Diese Art von Datenbank sichert das Programm nicht selbst", self.texts())

    def test_only_effective_sign_out_limits(self):
        for everyone, admin, outside, expected in (
                ("12", "24", "", "Ohne Aktivität: für alle nach 12 Stunden."),            # the shorter one applies
                ("12", "1", "4", "für alle nach 12 Stunden, für Administratoren nach 1 Stunde, beim Zugriff von außen nach 4"),
                ("0", "", "2", "beim Zugriff von außen nach 2 Stunden; sonst abgeschaltet."),
                ("720", "", "4", "Ohne Aktivität: beim Zugriff von außen nach 4 Stunden; sonst abgeschaltet. Eine Anmeldung, "
                                 "die 14 Tage"),                                          # expires earlier anyway
                ("abc", "inf", "nan", "Automatische Abmeldung: Abgeschaltet.")):          # damaged settings: no crash
            set_setting("session_idle_hours", everyone)
            set_setting("session_idle_hours_admin", admin)
            set_setting("session_idle_hours_external", outside)
            self.assertIn(expected, self.texts(), (everyone, admin, outside))

    def test_encryption_is_not_overstated(self):
        self.everything_on()
        set_setting("ldap_server", "ldaps://dc1.example.org, dc2.example.org")       # the second one in plain text
        self.assertIn("Active Directory: nicht verschlüsselt", self.texts())
        set_setting("ldap_security", "ldaps")
        set_setting("ldap_verify_cert", "0")
        set_setting("smtp_verify_cert", "0")
        self.assertIn("Active Directory: verschlüsselt (TLS), das Zertifikat wird aber nicht geprüft", self.texts())
        self.assertIn("Mailserver: verschlüsselt (TLS), das Zertifikat wird aber nicht geprüft", self.texts())
        with self.app.test_request_context():
            self.assertLessEqual({"admin.email", "admin.ldap"}, {p.endpoint for p in record.open_points(True)})

        set_setting("ldap_verify_cert", "1")
        set_setting("ldap_check_hostname", "0")
        self.assertIn("der Servername im Zertifikat wird aber nicht geprüft", self.texts())

    def test_directory_server_without_service_account(self):
        self.everything_on()
        self.assertIn("gesuchte Namen an der Ausgabetheke. Bei der Selbstregistrierung", self.texts())
        set_setting("ldap_bind_dn", "")
        self.assertNotIn("gesuchte Namen", self.texts())
        self.assertIn("Passwort bei der Anmeldung, um sie zu prüfen", self.texts())

    def test_voluntary_second_factor_not_requested_internally(self):
        set_setting("mfa_internal", "skip")
        self.assertIn("Für alle freiwillig; bei der Anmeldung im internen Netz wird sie auch bei Personen", self.texts())

    def test_directory_data_of_accounts_after_ad_was_switched_off(self):
        self.assertNotIn("Verzeichnispfad", self.texts())
        db.session.add(User(username="ad", role="reader", auth_source="ldap", ldap_dn="CN=x"))
        db.session.commit()
        self.assertIn("Verzeichnispfad", self.texts())

    def test_no_secrets_and_no_people_in_the_document(self):
        self.everything_on()
        set_setting("ldap_bind_password", "Qzxsecret1")
        set_setting("smtp_password", "Qzxsecret2")
        db.session.commit()
        page = self.client().get(PRINT).get_data(as_text=True)
        for word in ("Qzxsecret", r"Anna\b", r"Vera\b", "CN=svc"):
            self.assertNotRegex(page, rf"\b{word}")


class PrintPageTests(Base):
    def test_blank_lines_and_language(self):
        c = self.client()
        page = c.get(PRINT).get_data(as_text=True)
        self.assertIn('<html lang="de">', page)
        self.assertIn('class="blank"', page)
        self.assertNotIn("data-autoprint", page)       # look at it first, then print
        self.assertNotRegex(page, r"\bstyle=")
        User.query.filter_by(username="anna").one().language = "en"
        db.session.commit()
        page = c.get(PRINT).get_data(as_text=True)
        self.assertIn('<html lang="en">', page)
        self.assertIn("Record of the controller under Art. 30(1) GDPR", page)
        text = re.sub(r"<[^>]+>", " ", page)
        self.assertNotRegex(text, r"\b(und|der|die|nicht)\b")


if __name__ == "__main__":
    unittest.main()
