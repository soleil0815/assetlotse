"""AssetLotse-specific: confidential details, open-ended issue, templates, categories, number search."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("ASSETLOTSE_DATA_DIR", tempfile.mkdtemp(prefix="assetlotse-test-"))

from assetlotse import create_app  # noqa: E402
from assetlotse.models import (Asset, Group, Loan, SecretAccess, User, db, get_setting,  # noqa: E402
                               set_setting)

PW = "geheim12345"
KEY = "448899-112233-556677-001122-334455-667788-990011-223344"


class Base(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        from assetlotse.models import ensure_indexes
        ensure_indexes()   # as on a real start: among other things unique inventory/serial numbers
        from flask import g

        def _fresh():
            g.pop("_login_user", None)
            g.pop("_assetlotse_locale", None)
        self.app.before_request_funcs.setdefault(None, []).insert(0, _fresh)
        self.it, self.hr = Group(name="IT"), Group(name="Personal")
        db.session.add_all([self.it, self.hr])
        db.session.commit()
        self.admin = self.make("admin", "admin")
        self.vera = self.make("vera", "manager", [self.it])       # manager of the IT group
        self.hans = self.make("hans", "manager", [self.hr])       # manager of the Personal group
        self.mia = self.make("mia", "reader", [self.it])
        self.c = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def make(self, name, role, groups=()):
        u = User(username=name, display_name=name.title(), role=role, email=f"{name}@example.org")
        u.set_password(PW)
        u.groups = list(groups)
        db.session.add(u)
        db.session.commit()
        return u

    def login(self, name):
        self.c = self.app.test_client()
        r = self.c.post("/login", data={"username": name, "password": PW})
        self.assertEqual(r.status_code, 302)

    def laptop(self, secret=KEY, **kw):
        # inventory/serial numbers are unique: the first laptop gets IT-0042/SN-1, further ones consecutive numbers
        n = Asset.query.count()
        a = Asset(name=kw.pop("name", "Laptop Dell"), category="Laptop",
                  inventory_no=kw.pop("inventory_no", "IT-0042" if n == 0 else f"IT-{42 + n:04d}"),
                  serial_number=kw.pop("serial_number", "SN-1" if n == 0 else f"SN-{n + 1}"),
                  group_id=kw.pop("group_id", self.it.id), **kw)
        if secret:
            a.set_secret(secret)
        db.session.add(a)
        db.session.commit()
        return a


class SecretTests(Base):
    def test_stored_encrypted_and_readable(self):
        a = self.laptop()
        self.assertTrue(a.secret.startswith("enc:"))
        self.assertNotIn("448899", a.secret)
        self.assertEqual(a.get_secret(), KEY)
        self.assertIsNotNone(a.secret_updated_at)

    def test_create_with_secret_via_form_is_logged(self):
        self.login("vera")
        self.c.post("/gegenstaende/neu", data={"name": "USB-Stick", "secret": "PIN 4711", "group_id": self.it.id,
                                               "quantity": "1"})
        a = Asset.query.one()
        self.assertEqual(a.get_secret(), "PIN 4711")
        self.assertEqual([(e.user_id, e.action) for e in a.secret_log], [(self.vera.id, "change")])

    def test_not_in_detail_page_until_revealed(self):
        a = self.laptop()
        self.login("vera")
        html = self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True)
        self.assertNotIn(KEY, html)
        self.assertIn("Vertrauliche Angaben", html)
        r = self.c.post(f"/gegenstaende/{a.id}/vertraulich")
        self.assertEqual(r.status_code, 200)
        self.assertIn(KEY, r.get_data(as_text=True))
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        self.assertEqual([(e.user_id, e.action) for e in SecretAccess.query], [(self.vera.id, "view")])
        # the log is shown on the detail page
        self.assertIn("angezeigt", self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True))

    def test_only_managers_of_this_item(self):
        a = self.laptop()
        self.login("mia")
        html = self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True)
        self.assertNotIn("Vertrauliche Angaben", html)
        self.assertEqual(self.c.post(f"/gegenstaende/{a.id}/vertraulich").status_code, 403)
        self.login("hans")   # manager of another group
        self.assertEqual(self.c.post(f"/gegenstaende/{a.id}/vertraulich").status_code, 403)
        self.assertEqual(SecretAccess.query.count(), 0)
        self.login("admin")
        self.assertIn(KEY, self.c.post(f"/gegenstaende/{a.id}/vertraulich").get_data(as_text=True))

    def test_reveal_needs_post(self):
        a = self.laptop()
        self.login("vera")
        self.assertEqual(self.c.get(f"/gegenstaende/{a.id}/vertraulich").status_code, 405)

    def test_edit_form_never_contains_secret_and_empty_field_keeps_it(self):
        a = self.laptop()
        self.login("vera")
        html = self.c.get(f"/gegenstaende/{a.id}/bearbeiten").get_data(as_text=True)
        self.assertNotIn(KEY, html)
        self.assertIn("bereits vertrauliche Angaben hinterlegt", html)
        self.c.post(f"/gegenstaende/{a.id}/bearbeiten", data={"name": "Laptop Dell 2", "group_id": self.it.id,
                                                               "quantity": "1", "secret": ""})
        db.session.refresh(a)
        self.assertEqual((a.name, a.get_secret()), ("Laptop Dell 2", KEY))
        self.assertEqual(SecretAccess.query.count(), 0)

    def test_replace_and_delete(self):
        a = self.laptop()
        self.login("vera")
        self.c.post(f"/gegenstaende/{a.id}/bearbeiten", data={"name": a.name, "group_id": self.it.id,
                                                               "quantity": "1", "secret": "neu"})
        db.session.refresh(a)
        self.assertEqual(a.get_secret(), "neu")
        self.c.post(f"/gegenstaende/{a.id}/bearbeiten", data={"name": a.name, "group_id": self.it.id,
                                                               "quantity": "1", "remove_secret": "1"})
        db.session.refresh(a)
        self.assertEqual((a.secret, a.has_secret, a.secret_updated_at), ("", False, None))
        self.assertEqual([e.action for e in SecretAccess.query.order_by(SecretAccess.id)], ["change", "delete"])

    def test_never_exported(self):
        self.laptop()
        self.login("admin")
        text = self.c.get("/gegenstaende/export.csv").get_data(as_text=True)
        self.assertNotIn(KEY, text)
        self.assertNotIn("enc:", text)
        self.assertIn("IT-0042", text)

    def test_wrong_key_gives_message_not_error(self):
        a = self.laptop()
        a.secret = "enc:kaputt"
        db.session.commit()
        self.login("vera")
        r = self.c.post(f"/gegenstaende/{a.id}/vertraulich", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("nicht lesbar", r.get_data(as_text=True))
        self.assertEqual(SecretAccess.query.count(), 0)

    def test_access_log_follows_retention(self):
        from assetlotse.retention import run_retention
        a = self.laptop()
        db.session.add_all([SecretAccess(asset_id=a.id, user_id=self.vera.id, at=datetime.now() - timedelta(days=500)),
                            SecretAccess(asset_id=a.id, user_id=self.vera.id, at=datetime.now())])
        db.session.commit()
        res = run_retention()
        self.assertEqual(res["secret_log"], 1)
        self.assertEqual(SecretAccess.query.count(), 1)

    def test_log_survives_deleting_item_and_user(self):
        a = self.laptop()
        self.login("vera")
        self.c.post(f"/gegenstaende/{a.id}/vertraulich")
        self.c.post(f"/gegenstaende/{a.id}/loeschen")
        self.assertEqual(Asset.query.count(), 0)
        entries = SecretAccess.query.order_by(SecretAccess.id).all()
        self.assertEqual([e.action for e in entries], ["view", "remove"])
        self.assertEqual({e.asset_id for e in entries}, {None})
        self.assertEqual(entries[0].asset_label, "Laptop Dell (IT-0042)")
        self.assertEqual(entries[0].user_label, "Vera (vera)")

    def test_general_items_only_for_admins(self):
        """“General” does not open secrets – not even for managers without a group."""
        a = self.laptop(group_id=None)
        boss = self.make("boss", "manager")          # manager without a group (manages the entire stock)
        for name in ("vera", "hans", "boss"):
            self.login(name)
            with self.subTest(name=name):
                self.assertEqual(self.c.post(f"/gegenstaende/{a.id}/vertraulich").status_code, 403)
                self.assertNotIn("Anzeigen</button>", self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True))
        # may still edit the item, but not overwrite the secret
        self.login("boss")
        r = self.c.post(f"/gegenstaende/{a.id}/bearbeiten", data={"name": "Neu", "quantity": "1", "secret": "x"},
                        follow_redirects=True)
        self.assertIn("nicht gespeichert", r.get_data(as_text=True))
        db.session.refresh(a)
        self.assertEqual((a.name, a.get_secret()), ("Neu", KEY))
        self.login("admin")
        self.assertIn(KEY, self.c.post(f"/gegenstaende/{a.id}/vertraulich").get_data(as_text=True))

    def test_losing_last_group_does_not_open_secrets(self):
        a = self.laptop()
        other = self.laptop(group_id=self.hr.id, inventory_no="HR-1")
        self.login("hans")
        self.assertEqual(self.c.post(f"/gegenstaende/{other.id}/vertraulich").status_code, 200)
        self.c.post("/logout")
        self.login("admin")
        self.c.post(f"/admin/gruppen/{self.hr.id}/loeschen", follow_redirects=True)
        self.assertIsNone(db.session.get(Group, self.hr.id))     # this way hans loses his only group
        self.c.post("/logout")
        self.login("hans")
        for x in (a, other):
            with self.subTest(asset=x.name):
                self.assertEqual(self.c.post(f"/gegenstaende/{x.id}/vertraulich").status_code, 403)


class OpenEndedLoanTests(Base):
    def test_defaults(self):
        self.assertEqual(get_setting("loan_days"), "0")
        self.assertEqual(get_setting("self_checkout"), "0")
        self.assertEqual(get_setting("org_name"), "AssetLotse")

    def test_issue_without_due_date_by_default(self):
        a = self.laptop()
        self.login("vera")
        r = self.c.post(f"/gegenstaende/{a.id}/ausgeben", data={"user_id": self.mia.id}, follow_redirects=True)
        self.assertIn("unbefristet", r.get_data(as_text=True))
        loan = Loan.query.one()
        self.assertIsNone(loan.due_at)
        self.assertFalse(loan.is_overdue)
        self.assertIsNone(loan.days_left)

    def test_due_date_or_open_ended_by_choice(self):
        set_setting("loan_days", "14")
        db.session.commit()
        a, b, c = self.laptop(), self.laptop(name="B", inventory_no="2"), self.laptop(name="C", inventory_no="3")
        self.login("vera")
        self.c.post(f"/gegenstaende/{a.id}/ausgeben", data={"user_id": self.mia.id})
        self.c.post(f"/gegenstaende/{b.id}/ausgeben", data={"user_id": self.mia.id, "no_due": "1"})
        self.c.post(f"/gegenstaende/{c.id}/ausgeben", data={"user_id": self.mia.id, "due_at": "2030-05-01"})
        due = {l.asset_id: l.due_at for l in Loan.query}
        self.assertEqual(due, {a.id: date.today() + timedelta(days=14), b.id: None, c.id: date(2030, 5, 1)})

    def test_open_ended_never_overdue_extended_or_reminded(self):
        from assetlotse.mailer import collect_due, send_manual_reminder
        set_setting("mail_reminder", "1")
        set_setting("mail_overdue", "1")
        db.session.commit()
        a = self.laptop()
        loan = Loan(asset_id=a.id, user_id=self.mia.id, due_at=None, loaned_at=datetime.now() - timedelta(days=900))
        db.session.add(loan)
        db.session.commit()
        self.assertEqual(collect_due(), {})
        with self.app.test_request_context():
            set_setting("mail_enabled", "1")
            set_setting("smtp_host", "localhost")
            ok, msg = send_manual_reminder(loan)
        self.assertFalse(ok)
        self.login("mia")
        self.c.post(f"/ausleihen/{loan.id}/verlaengern")
        db.session.refresh(loan)
        self.assertEqual((loan.due_at, loan.extensions), (None, 0))
        self.login("admin")
        self.assertNotIn("Laptop Dell", self.c.get("/ausleihen?ansicht=ueberfaellig").get_data(as_text=True))
        html = self.c.get("/ausleihen").get_data(as_text=True)
        self.assertIn("unbefristet", html)
        self.assertNotIn("Verlängern</button>", html)

    def test_staff_cannot_take_items_without_self_checkout(self):
        a = self.laptop()
        self.login("mia")
        html = self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True)
        self.assertNotIn("Für mich ausleihen", html)
        self.assertIn("von der Verwaltung", html)
        self.assertEqual(self.c.post(f"/gegenstaende/{a.id}/ausgeben").status_code, 403)
        self.assertEqual(Loan.query.count(), 0)

    def test_my_items_shows_issued_items(self):
        a = self.laptop()
        db.session.add(Loan(asset_id=a.id, user_id=self.mia.id, due_at=None, note="mit Netzteil"))
        db.session.commit()
        self.login("mia")
        html = self.c.get("/ausleihen").get_data(as_text=True)
        self.assertIn("Meine Gegenstände", html)
        self.assertIn("Laptop Dell", html)
        self.assertIn("mit Netzteil", html)
        self.assertIn("Ihnen ist 1 Gegenstand ausgegeben.", self.c.get("/").get_data(as_text=True))


class FormTests(Base):
    def test_template_copies_details_and_photo_but_not_numbers_or_secret(self):
        a = self.laptop(manufacturer="Dell", model="Latitude 5440", location="", description="mit Netzteil")
        a.image_file = "abc.jpg"
        db.session.commit()
        self.login("vera")
        html = self.c.get(f"/gegenstaende/neu?vorlage={a.id}").get_data(as_text=True)
        for text in ('value="Laptop Dell"', 'value="Latitude 5440"', "mit Netzteil", 'value="Laptop"', "abc.jpg",
                     f'name="image_from" value="{a.id}"'):
            self.assertIn(text, html)
        for text in ('value="IT-0042"', 'value="SN-1"', KEY):
            self.assertNotIn(text, html)

    def test_template_of_foreign_group_is_ignored(self):
        a = self.laptop(group_id=self.hr.id, manufacturer="Geheimfirma")
        self.login("vera")
        self.assertNotIn("Geheimfirma", self.c.get(f"/gegenstaende/neu?vorlage={a.id}").get_data(as_text=True))

    def test_save_and_next_opens_template(self):
        self.login("vera")
        r = self.c.post("/gegenstaende/neu", data={"name": "USB-Stick", "category": "USB-Stick", "inventory_no": "U-1",
                                                   "group_id": self.it.id, "quantity": "1", "next_action": "another"})
        new = Asset.query.one()
        self.assertTrue(r.headers["Location"].endswith(f"/gegenstaende/neu?vorlage={new.id}"))

    def test_duplicate_numbers_rejected(self):
        self.laptop()
        self.login("vera")
        for field, value in (("inventory_no", "IT-0042"), ("inventory_no", "it-0042 "), ("serial_number", "sn-1")):
            r = self.c.post("/gegenstaende/neu", data={"name": "Zweiter", field: value, "group_id": self.it.id,
                                                       "quantity": "1"}, follow_redirects=True)
            html = r.get_data(as_text=True)
            self.assertIn("ist bereits vergeben (bei „Laptop Dell“)", html)
            self.assertIn('value="Zweiter"', html)          # input stays in the form
            self.assertEqual(Asset.query.count(), 1)

    def test_name_required(self):
        self.login("vera")
        r = self.c.post("/gegenstaende/neu", data={"name": " ", "quantity": "1"}, follow_redirects=True)
        self.assertIn("Bezeichnung ist erforderlich", r.get_data(as_text=True))
        self.assertEqual(Asset.query.count(), 0)


class InventoryTests(Base):
    def test_category_filter_and_suggestions(self):
        self.laptop(secret="")
        db.session.add(Asset(name="Headset", category="Audio", quantity=5))
        db.session.commit()
        self.login("vera")
        html = self.c.get("/gegenstaende?kategorie=Audio").get_data(as_text=True)
        self.assertIn("Headset", html)
        self.assertNotIn("Laptop Dell", html)
        form = self.c.get("/gegenstaende/neu").get_data(as_text=True)
        self.assertIn('<option value="Audio">', form)
        self.assertIn('<option value="Laptop">', form)

    def test_search_by_serial_and_inventory_number(self):
        self.laptop(secret="", serial_number="5CG3381XYZ")
        self.login("mia")
        self.assertIn("Laptop Dell", self.c.get("/gegenstaende?q=5cg3381").get_data(as_text=True))
        self.assertIn("Laptop Dell", self.c.get("/gegenstaende?q=IT-0042").get_data(as_text=True))

    def test_desk_issue_by_serial_number(self):
        self.laptop(secret="", serial_number="5CG3381XYZ")
        self.login("vera")
        r = self.c.post("/theke", data={"modus": "ausgabe", "benutzer": "mia", "code": "5cg3381xyz", "auto": "1"},
                        follow_redirects=True)
        self.assertIn("an Mia ausgegeben", r.get_data(as_text=True))
        self.assertEqual(Loan.query.one().user_id, self.mia.id)

    def test_export_lists_holder(self):
        a = self.laptop(secret="")
        db.session.add(Loan(asset_id=a.id, user_id=self.mia.id, due_at=None))
        db.session.commit()
        self.login("vera")
        lines = self.c.get("/gegenstaende/export.csv").get_data(as_text=True).strip().splitlines()
        self.assertEqual(lines[0].lstrip("﻿").split(";")[-1], "Ausgegeben an")
        self.assertEqual(lines[1].split(";")[-1], "Mia")

    def test_pages_render_in_both_languages(self):
        a = self.laptop()
        db.session.add(Loan(asset_id=a.id, user_id=self.mia.id, due_at=None))
        db.session.commit()
        self.login("admin")
        for lang in ("de", "en"):
            self.c.post(f"/sprache/{lang}", data={"next": "/"})
            for url in ["/", "/gegenstaende", f"/gegenstaende/{a.id}", f"/gegenstaende/{a.id}/bearbeiten",
                        "/gegenstaende/neu", "/ausleihen", "/theke", "/theke?modus=rueckgabe", "/hilfe", "/info"]:
                with self.subTest(lang=lang, url=url):
                    self.assertEqual(self.c.get(url).status_code, 200)
            self.assertEqual(self.c.post(f"/gegenstaende/{a.id}/vertraulich").status_code, 200)


if __name__ == "__main__":
    unittest.main()


class LabelTests(Base):
    def test_code128_symbols(self):
        from assetlotse import labels as L
        self.assertEqual(len(L._PATTERNS), 107)
        for i, p in enumerate(L._PATTERNS):
            self.assertEqual(sum(map(int, p)), 13 if i == 106 else 11)
        v = L.code128_values("IT-0042")
        self.assertEqual(v[0], L.START_B)
        self.assertEqual(v[-1], L.STOP)
        self.assertEqual(v[-2], (v[0] + sum(i * x for i, x in enumerate(v[1:-2], start=1))) % 103)
        self.assertEqual(L.code128_values("20240042")[0], L.START_C)        # digits compact as Code C
        with self.assertRaises(ValueError):
            L.code128_values("Ü-12")

    def test_barcode_value_falls_back_to_internal_number(self):
        from assetlotse import labels as L
        a = self.laptop(secret="")
        self.assertEqual(L.barcode_value(a), "IT-0042")
        a.inventory_no = "Ü-12"
        self.assertEqual(L.barcode_value(a), f"#{a.id}")
        a.inventory_no = ""
        self.assertEqual(L.barcode_value(a), f"#{a.id}")

    def _pages(self, pdf: bytes) -> int:
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        import re
        return int(re.search(rb"/Type /Pages /Count (\d+)", pdf).group(1))

    def test_single_label_pdf(self):
        a = self.laptop()
        self.login("vera")
        r = self.c.get(f"/gegenstaende/{a.id}/etikett.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/pdf")
        self.assertEqual(self._pages(r.data), 1)
        self.assertIn(b"(IT-0042) Tj", r.data)
        self.assertNotIn(b"448899", r.data)          # confidential details never on the label
        self.assertIn(b"/MediaBox [0 0 175.75 82.2]", r.data)   # 62 × 29 mm
        r = self.c.get(f"/gegenstaende/{a.id}/etikett.pdf?anzahl=3")
        self.assertEqual(self._pages(r.data), 3)
        self.assertEqual(self._pages(self.c.get(f"/gegenstaende/{a.id}/etikett.pdf?anzahl=999").data), 50)

    def test_labels_for_selection(self):
        self.laptop(secret="")
        self.laptop(secret="", name="Zweiter", inventory_no="IT-0043")
        db.session.add(Asset(name="Headset", category="Audio"))
        db.session.add(Asset(name="Fremd", category="Laptop", group_id=self.hr.id))
        db.session.commit()
        self.login("vera")
        r = self.c.get("/gegenstaende/etiketten.pdf?kategorie=Laptop")
        self.assertEqual(self._pages(r.data), 2)       # own group only, laptops only
        self.assertNotIn(b"Fremd", r.data)
        r = self.c.get("/gegenstaende/etiketten.pdf?kategorie=Gibtsnicht", follow_redirects=True)
        self.assertIn("Keine Gegenstände für Etiketten", r.get_data(as_text=True))

    def test_label_dialog_shows_the_total_and_the_limit(self):
        self.laptop(secret="")
        self.laptop(secret="", name="Zweiter", inventory_no="IT-0043")
        db.session.add(Asset(name="Fremd", category="Laptop", group_id=self.hr.id))
        db.session.commit()
        self.login("vera")
        html = self.c.get("/gegenstaende?kategorie=Laptop").get_data(as_text=True)
        self.assertIn('data-label-items="2"', html)    # only the items this person manages
        self.assertIn("2 Gegenstände in dieser Auswahl", html)
        self.assertIn('max="10"', html)
        html = self.c.get("/gegenstaende?kategorie=Gibtsnicht").get_data(as_text=True)
        self.assertIn("keine Gegenstände, die Sie verwalten", html)
        import assetlotse.views.assets as views
        real = views._label_items
        views._label_items = lambda f: 600              # a selection with 600 items, without creating them
        try:
            html = self.c.get("/gegenstaende").get_data(as_text=True)
        finally:
            views._label_items = real
        self.assertIn("Die Auswahl hat 600 Gegenstände – höchstens 500 Etiketten pro Druck", html)
        self.assertIn('class="btn primary" disabled', html)

    def test_labels_only_for_managers(self):
        a = self.laptop()
        self.login("mia")
        self.assertEqual(self.c.get(f"/gegenstaende/{a.id}/etikett.pdf").status_code, 403)
        self.assertEqual(self.c.get("/gegenstaende/etiketten.pdf").status_code, 403)
        self.login("hans")
        self.assertEqual(self.c.get(f"/gegenstaende/{a.id}/etikett.pdf").status_code, 403)

    def test_print_page_one_label_per_sheet_in_portrait(self):
        """2.11.0: the dialog opens a print page instead of the PDF – a web page starts the print dialog in portrait,
        which is how Brother QL drivers describe the 62 × 29 mm label (the PDF made the browser pick landscape)."""
        self.laptop(secret="")
        self.laptop(secret="", name="Zweiter <b>", inventory_no="IT-0043")
        db.session.add(Asset(name="Fremd", category="Laptop", group_id=self.hr.id))
        db.session.commit()
        self.login("vera")
        index = self.c.get("/gegenstaende?kategorie=Laptop").get_data(as_text=True)
        self.assertIn('action="/gegenstaende/etiketten"', index)              # the dialog opens the print page
        r = self.c.get("/gegenstaende/etiketten?kategorie=Laptop&anzahl=2&fusszeile=IT+%C2%B7+123")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], "private, no-store")
        self.assertEqual(html.count('<div class="label"><svg'), 4)             # 2 items × 2 copies
        self.assertNotIn("Fremd", html)                                         # own group only
        self.assertIn("Zweiter &lt;b&gt;", html)                                # escaped
        self.assertIn("IT · 123", html)
        self.assertIn('width="62mm" height="29mm"', html)
        self.assertIn("data-autoprint", html)
        self.assertIn('href="/gegenstaende/etiketten.pdf?kategorie=Laptop&amp;fusszeile=IT+%C2%B7+123&amp;anzahl=2"', html)
        self.assertIn('<html lang="de">', html)
        self.assertNotIn("style=", html)                                        # CSP: no inline styles
        css = (Path(__file__).resolve().parent.parent / "assetlotse/static/css/labels.css").read_text()
        self.assertNotIn("size:", css.split("@page", 1)[1].split("}", 1)[0])    # no orientation: it would turn the page
        a = Asset.query.filter_by(inventory_no="IT-0042").one()
        html = self.c.get(f"/gegenstaende/{a.id}/etikett?anzahl=3").get_data(as_text=True)
        self.assertEqual(html.count('<div class="label"><svg'), 3)
        self.assertIn(f'href="/gegenstaende/{a.id}/etikett.pdf?anzahl=3"', html)
        r = self.c.get("/gegenstaende/etiketten?kategorie=Gibtsnicht", follow_redirects=True)
        self.assertIn("Keine Gegenstände für Etiketten", r.get_data(as_text=True))
        # url_for options from the address never get into the PDF link
        html = self.c.get(f"/gegenstaende/{a.id}/etikett?_external=1&_scheme=javascript&_anchor=x&x=1").get_data(
            as_text=True)
        self.assertIn(f'href="/gegenstaende/{a.id}/etikett.pdf"', html)
        self.assertNotIn("javascript", html)
        for odd in ("asset_id=7", "_method=POST", "endpoint=x"):                # no error page either
            self.assertEqual(self.c.get(f"/gegenstaende/{a.id}/etikett?{odd}").status_code, 200, odd)
            self.assertEqual(self.c.get(f"/gegenstaende/etiketten?{odd}").status_code, 200, odd)
        self.login("mia")
        self.assertEqual(self.c.get(f"/gegenstaende/{a.id}/etikett").status_code, 403)
        self.assertEqual(self.c.get("/gegenstaende/etiketten").status_code, 403)

    def test_print_page_and_pdf_share_the_layout(self):
        from assetlotse import labels
        lab = labels.Label("Aspire A315-43", "Laptop · Acer · S/N NXK7UEV00621", "HW020", "AAP - Assets")
        items = labels.layout(lab)
        texts = [i.text for i in items if isinstance(i, labels.Text)]
        self.assertEqual(texts, ["Aspire A315-43", "Laptop · Acer · S/N NXK7UEV00621", "HW020", "AAP - Assets"])
        svg = labels.svg(lab)
        pdf = labels.page_content(lab).decode("latin-1")
        bars = [i for i in items if isinstance(i, labels.Bar)]
        self.assertEqual(pdf.count(" re"), len(bars))
        import re
        self.assertEqual(re.search(r'<path d="([^"]*)"', svg).group(1).count("z"), len(bars))
        self.assertIn('<text x="7.09"', svg)                                    # margin 2.5 mm
        self.assertIn('font-weight="bold">Aspire A315-43</text>', svg)

    def test_umlauts_and_special_characters_in_text(self):
        a = self.laptop(secret="", name="Schlüssel (Haus) \\ Ä", inventory_no="Ü-12")
        self.login("admin")
        pdf = self.c.get(f"/gegenstaende/{a.id}/etikett.pdf").data
        self.assertIn(b"Schl\\374ssel \\(Haus\\) \\\\ \\304", pdf)
        self.assertIn(f"(\\334-12 \\(#{a.id}\\)) Tj".encode(), pdf)   # inventory number readable, barcode #ID

    def test_clean_footer(self):
        from assetlotse.labels import clean_footer
        self.assertEqual(clean_footer("  Firma GmbH\n– IT\t· 0123  "), "Firma GmbH – IT · 0123")
        self.assertEqual(clean_footer(None), "")
        self.assertEqual(len(clean_footer("x" * 200)), 80)

    def test_footer_defaults_to_organization_until_set(self):
        a = self.laptop(secret="")
        set_setting("org_name", "Institut Alt")
        self.login("vera")
        self.assertIn(b"(Institut Alt) Tj", self.c.get(f"/gegenstaende/{a.id}/etikett.pdf").data)
        set_setting("label_footer", "Firma GmbH - IT 0123")
        pdf = self.c.get(f"/gegenstaende/{a.id}/etikett.pdf").data
        self.assertIn(b"(Firma GmbH - IT 0123) Tj", pdf)
        self.assertNotIn(b"Institut Alt", pdf)
        set_setting("label_footer", "")                       # saved empty: no footer at all
        pdf = self.c.get(f"/gegenstaende/{a.id}/etikett.pdf").data
        self.assertNotIn(b"Institut Alt", pdf)
        self.assertNotIn(b"Firma GmbH", pdf)

    def test_footer_from_print_dialog_applies_to_this_print_only(self):
        a = self.laptop(secret="")
        set_setting("label_footer", "Zentral")
        self.login("vera")
        pdf = self.c.get(f"/gegenstaende/{a.id}/etikett.pdf?fusszeile=Nur+heute%0Ajetzt").data
        self.assertIn(b"(Nur heute jetzt) Tj", pdf)            # one line, control characters removed
        self.assertNotIn(b"Zentral", pdf)
        self.assertNotIn(b"Zentral", self.c.get(f"/gegenstaende/{a.id}/etikett.pdf?fusszeile=").data)
        self.assertIn(b"(Zentral) Tj", self.c.get("/gegenstaende/etiketten.pdf").data)
        self.assertEqual(get_setting("label_footer"), "Zentral")

    def test_copies_per_item_for_selection(self):
        self.laptop(secret="")
        self.laptop(secret="", name="Zweiter", inventory_no="IT-0043")
        self.login("vera")
        self.assertEqual(self._pages(self.c.get("/gegenstaende/etiketten.pdf?anzahl=3").data), 6)
        self.assertEqual(self._pages(self.c.get("/gegenstaende/etiketten.pdf?anzahl=99").data), 20)   # at most 10 each
        from assetlotse import labels as L
        old = L.MAX_LABELS
        L.MAX_LABELS = 5
        try:
            r = self.c.get("/gegenstaende/etiketten.pdf?anzahl=3", follow_redirects=True)
            self.assertIn("weniger je Gegenstand", r.get_data(as_text=True))
        finally:
            L.MAX_LABELS = old

    def test_print_dialog_and_setting(self):
        a = self.laptop(secret="")
        set_setting("label_footer", "Firma GmbH – IT")
        self.login("vera")
        html = self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True)
        self.assertIn('data-dialog-open="label-dlg"', html)
        self.assertIn('name="fusszeile" maxlength="80" value="Firma GmbH – IT"', html)
        self.assertIn('max="50"', html)
        html = self.c.get("/gegenstaende?kategorie=Laptop").get_data(as_text=True)
        self.assertIn('name="kategorie" value="Laptop"', html)
        self.assertIn('max="10"', html)
        self.login("mia")
        self.assertNotIn("label-dlg", self.c.get(f"/gegenstaende/{a.id}").get_data(as_text=True))
        self.login("admin")
        r = self.c.post("/admin/einstellungen", data={"tab": "ausgabe", "label_footer": " Neu\nGmbH ",
                                                       "loan_days": "14"}, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(get_setting("label_footer"), "Neu GmbH")


class DashboardTests(Base):
    def test_key_figures_and_categories(self):
        a = self.laptop(secret="")
        h = Asset(name="Headset", category="Audio", quantity=4, group_id=self.it.id)
        db.session.add(h)
        db.session.commit()
        db.session.add_all([Loan(asset_id=a.id, user_id=self.mia.id, due_at=date.today() - timedelta(days=2)),
                            Loan(asset_id=h.id, user_id=self.mia.id, due_at=date.today() + timedelta(days=3))])
        db.session.commit()
        self.login("vera")
        html = self.c.get("/").get_data(as_text=True)
        self.assertIn("Bestand nach Kategorie", html)
        self.assertIn("40 % ausgelastet", html)          # 2 of 5 pieces issued
        self.assertIn("1 in den nächsten 7 Tagen fällig", html)
        self.assertIn('class="pct-25"', html)             # Audio: 1 of 4 (2.5.0: class instead of style)
        self.login("mia")
        self.assertNotIn("Bestand nach Kategorie", self.c.get("/").get_data(as_text=True))


class ReviewRegressionTests(Base):
    """Findings from the 1.1.0 code review."""

    def test_moving_item_into_own_group_does_not_reveal_secret(self):
        a = self.laptop(group_id=None)                      # “General”: key for admins only
        self.login("vera")
        self.c.post(f"/gegenstaende/{a.id}/bearbeiten", data={"name": a.name, "quantity": "1",
                                                               "group_id": self.it.id, "secret": "überschrieben"})
        db.session.refresh(a)
        self.assertIsNone(a.group_id)
        self.assertEqual(a.get_secret(), KEY)
        self.assertEqual(self.c.post(f"/gegenstaende/{a.id}/vertraulich").status_code, 403)

    def test_manager_cannot_delete_item_with_hidden_secret(self):
        a = self.laptop(group_id=None)
        self.login("vera")
        self.c.post(f"/gegenstaende/{a.id}/loeschen")
        self.assertEqual(Asset.query.count(), 1)

    def test_hash_code_is_internal_id_not_name_search(self):
        beamer = Asset(name="Beamer", quantity=1)
        other = Asset(name="Leihgerät #4x", quantity=1)
        db.session.add_all([beamer, other])
        db.session.commit()
        self.login("admin")
        self.c.post("/theke", data={"modus": "ausgabe", "benutzer": "mia", "code": f"#{beamer.id}", "auto": "1"})
        self.assertEqual([l.asset_id for l in Loan.query], [beamer.id])
        # name search only offers a choice – never an automatic issue
        self.c.post("/theke", data={"modus": "ausgabe", "benutzer": "vera", "code": "Leihg", "auto": "1"})
        self.assertEqual(Loan.query.count(), 1)

    def test_inventory_number_must_not_start_with_hash(self):
        self.login("admin")
        r = self.c.post("/gegenstaende/neu", data={"name": "X", "inventory_no": "#7", "quantity": "1"},
                        follow_redirects=True)
        self.assertIn("nicht mit „#“ beginnen", r.get_data(as_text=True))
        self.assertEqual(Asset.query.count(), 0)

    def test_staff_do_not_see_who_has_items(self):
        a = self.laptop(secret="")
        db.session.add(Loan(asset_id=a.id, user_id=self.vera.id, due_at=None))
        db.session.commit()
        self.login("mia")
        html = self.c.get("/gegenstaende").get_data(as_text=True)
        self.assertNotIn("Ausgegeben an", html)
        self.assertNotIn("Vera", html.split("<main")[1])
        self.login("vera")
        self.assertIn("Vera", self.c.get("/gegenstaende").get_data(as_text=True).split("<main")[1])

    def test_long_inventory_number_falls_back_but_is_printed(self):
        from assetlotse import labels as L
        a = self.laptop(secret="", inventory_no="INSTITUT-IT-2026-000042")
        self.assertEqual(L.barcode_value(a), f"#{a.id}")
        self.assertEqual(L.label_for(a).text, f"INSTITUT-IT-2026-000042 (#{a.id})")
        a.inventory_no = "1234567890123456"                 # digits: compact as Code C, is kept
        self.assertEqual(L.barcode_value(a), "1234567890123456")

    def test_text_fits_with_umlauts_and_foreign_letters(self):
        from assetlotse import labels as L
        self.assertEqual(L.printable("Łódź Bu\u0308ro"), "Lódz Büro")   # ó exists in cp1252, ź does not; an NFD umlaut is composed
        inner = (L.LABEL_W_MM - 2 * L.MARGIN_MM) * L.MM
        t = L.fit("Überwachungsmonitor ÖÄÜ Größenverstellbar für Übungsräume", 9, inner, True)
        self.assertTrue(t.endswith("…"))
        self.assertLessEqual(L.text_width(t, 9, True), inner)


class _FakeConn:
    """Minimal LDAP stand-in for the people search: the name search (filter with *) returns the fixed entries
    (respecting size_limit), group queries return nothing – the groups come from memberOf."""

    def __init__(self, entries):
        self.entries, self.response, self.filters = entries, [], []

    def search(self, base, flt, scope, attributes=None, size_limit=0):
        self.filters.append(flt)
        if "=*" not in flt:
            self.response = []
            return False
        rows = self.entries[:size_limit] if size_limit else self.entries
        self.response = [{"type": "searchResEntry", "dn": dn, "attributes": a, "raw_attributes": {}}
                         for dn, a in rows]
        return True

    def unbind(self):
        pass


AD_CFG = {"ldap_server": "dc1.institut.local", "ldap_base_dn": "OU=Institut,DC=institut,DC=local",
          "ldap_bind_dn": "CN=svc,DC=institut,DC=local", "ldap_bind_password": "x", "ldap_user_attr": "sAMAccountName",
          "ldap_user_filter": "(objectClass=user)", "ldap_nested_groups": "0",
          "ldap_login_rules": "AL-Mitarbeiter", "ldap_manager_rules": "OU=IT,OU=Institut,DC=institut,DC=local",
          "ldap_admin_rules": "AL-Admins"}


def _ad_entry(sam, name, groups=(), ou="OU=Personal,OU=Institut,DC=institut,DC=local", uac=512,
              classes=("top", "person", "organizationalPerson", "user"), expires="9223372036854775807"):
    return (f"CN={name},{ou}", {"sAMAccountName": sam, "displayName": name, "mail": f"{sam}@institut.de",
                                "memberOf": [f"CN={g},OU=Gruppen,DC=institut,DC=local" for g in groups],
                                "userAccountControl": uac, "objectClass": list(classes), "accountExpires": expires})


class AdSearchTests(Base):
    def directory(self, entries):
        from unittest import mock
        from assetlotse.ldap_auth import Directory
        d = Directory(AD_CFG)
        conn = _FakeConn(entries)
        d.service_connection = mock.Mock(return_value=conn)
        return d, conn

    def test_only_people_allowed_by_the_rules_are_found(self):
        d, conn = self.directory([
            _ad_entry("amueller", "Anna Müller", ["AL-Mitarbeiter"]),
            _ad_entry("bmueller", "Bernd Müller", []),                                     # no rule -> invisible
            _ad_entry("cmueller", "Carla Müller", ["AL-Mitarbeiter"], uac=514),            # disabled in AD
            _ad_entry("dmueller", "Dirk Müller", [], ou="OU=IT,OU=Institut,DC=institut,DC=local"),   # OU rule
            _ad_entry("emueller", "Eva Müller", ["AL-Admins"]),
        ])
        found, more = d.search_users("Müller")
        self.assertEqual({u.username: u.role for u in found}, {"amueller": "reader", "dmueller": "manager", "emueller": "admin"})
        self.assertFalse(more)
        # same user filter as on login; in AD only active, non-expired people (server side)
        flt = conn.filters[0]
        self.assertTrue(flt.startswith("(&(objectClass=user)(|"))
        for part in ("(objectCategory=person)", "(!(userAccountControl:1.2.840.113556.1.4.803:=2))", "accountExpires>="):
            self.assertIn(part, flt)
        d2, conn2 = self.directory([])
        d2.search_users("a*)(cn=*")
        self.assertIn("a\\2a\\29\\28cn=\\2a", conn2.filters[0])

    def test_computers_groups_and_expired_accounts_are_hidden(self):
        d, _conn = self.directory([
            _ad_entry("PC-ANNA$", "PC-ANNA", ["AL-Mitarbeiter"], classes=("top", "user", "computer")),
            _ad_entry("abt-anna", "Abt-Annalen", ["AL-Mitarbeiter"], classes=("top", "group")),
            _ad_entry("anna.alt", "Anna Alt", ["AL-Mitarbeiter"], expires="130000000000000000"),   # 2012
            _ad_entry("anna", "Anna Neu", ["AL-Mitarbeiter"], expires="0"),
        ])
        found, _more = d.search_users("anna")
        self.assertEqual([u.username for u in found], ["anna"])

    def test_known_accounts_are_skipped_before_the_limit(self):
        entries = [_ad_entry(f"mueller{i:02}", f"Müller {i:02}", ["AL-Mitarbeiter"]) for i in range(12)]
        d, _conn = self.directory(entries)
        known = {f"Mueller{i:02}" for i in range(10)}          # case does not matter
        found, more = d.search_users("Müller", exclude=known)
        self.assertEqual([u.username for u in found], ["mueller10", "mueller11"])
        self.assertFalse(more)

    def test_candidate_budget_reports_more(self):
        entries = [_ad_entry(f"x{i}", f"Anna X{i}", []) for i in range(40)] + [_ad_entry("zett", "Anna Zett", ["AL-Mitarbeiter"])]
        d, _conn = self.directory(entries)
        found, more = d.search_users("anna", candidates=30)
        self.assertEqual(found, [])
        self.assertTrue(more)                                 # -> notice “please search more precisely”

    def test_short_query_and_missing_service_account(self):
        from assetlotse.ldap_auth import Directory, LDAPError
        d, conn = self.directory([_ad_entry("amueller", "Anna Müller", ["AL-Mitarbeiter"])])
        self.assertEqual(d.search_users("A"), ([], False))
        self.assertEqual(conn.filters, [])
        with self.assertRaises(LDAPError):
            Directory({**AD_CFG, "ldap_bind_dn": ""}).search_users("Anna")

    def _enable_ad(self):
        for k, v in AD_CFG.items():
            set_setting(k, v)
        set_setting("ldap_enabled", "1")
        db.session.commit()

    def _ldap_user(self, username, role="reader", name="Anna Müller"):
        from assetlotse.ldap_auth import LDAPUser
        return LDAPUser(username=username, dn=f"CN={name},OU=Personal,OU=Institut,DC=institut,DC=local",
                        display_name=name, email=f"{username}@institut.de", groups=[], role=role)

    def test_desk_shows_ad_people_and_takes_them_over(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory
        self._enable_ad()
        self.laptop(secret="", group_id=None)        # “General” – anyone may get it
        self.login("vera")
        with mock.patch.object(Directory, "search_users", return_value=([self._ldap_user("amueller")], False)):
            html = self.c.get("/theke?modus=ausgabe&benutzer=Müller").get_data(as_text=True)
        self.assertIn("Aus dem Active Directory", html)
        self.assertIn("amueller@institut.de", html)
        self.assertIsNone(User.query.filter_by(username="amueller").first())
        # take over: the server checks the person again in AD
        with mock.patch.object(Directory, "check_account", return_value=self._ldap_user("amueller")) as chk:
            r = self.c.post("/theke/ad-konto", data={"username": "amueller"})
        chk.assert_called_once_with("amueller")
        self.assertIn("benutzer=amueller", r.headers["Location"])
        anna = User.query.filter_by(username="amueller").one()
        self.assertEqual((anna.auth_source, anna.role, anna.display_name, anna.password_hash),
                         ("ldap", "reader", "Anna Müller", None))
        self.assertNotIn("Administrator", html.split("Aus dem Active Directory")[1].split("</section>")[0])
        self.c.post("/theke", data={"modus": "ausgabe", "benutzer": "amueller", "code": "IT-0042", "auto": "1"})
        self.assertEqual(Loan.query.one().user_id, anna.id)

    def test_takeover_refused_when_not_allowed_or_disabled(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory
        self._enable_ad()
        self.login("vera")
        for result in (None, self._ldap_user("bmueller", role=None)):
            with self.subTest(result=result), \
                    mock.patch.object(Directory, "check_account", return_value=result):
                r = self.c.post("/theke/ad-konto", data={"username": "bmueller"}, follow_redirects=True)
                self.assertIn("nicht (mehr) für AssetLotse freigegeben", r.get_data(as_text=True))
        self.assertIsNone(User.query.filter_by(username="bmueller").first())

    def test_local_account_is_never_taken_over(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory
        self._enable_ad()
        self.login("vera")
        with mock.patch.object(Directory, "check_account", return_value=self._ldap_user("mia")):
            r = self.c.post("/theke/ad-konto", data={"username": "mia"}, follow_redirects=True)
        self.assertIn("bereits ein lokales Konto", r.get_data(as_text=True))
        db.session.refresh(self.mia)
        self.assertEqual(self.mia.auth_source, "local")

    def test_only_managers_and_only_with_ad(self):
        self.login("mia")
        self.assertEqual(self.c.post("/theke/ad-konto", data={"username": "x"}).status_code, 403)
        self.login("vera")
        self.assertEqual(self.c.post("/theke/ad-konto", data={"username": "x"}).status_code, 400)   # AD off

    def test_ad_error_does_not_break_desk(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory, LDAPError
        self._enable_ad()
        self.login("vera")
        with mock.patch.object(Directory, "search_users", side_effect=LDAPError("Bind abgelehnt DSID-0815")):
            r = self.c.get("/theke?modus=ausgabe&benutzer=Mi")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertNotIn("DSID-0815", html)          # technical details for administrators only
        self.assertIn("nicht erreichbar", html)
        self.assertIn("Mia", html)                  # local matches still there
        self.login("admin")
        with mock.patch.object(Directory, "search_users", side_effect=LDAPError("Bind abgelehnt DSID-0815")):
            self.assertIn("DSID-0815", self.c.get("/theke?modus=ausgabe&benutzer=Mi").get_data(as_text=True))

    def test_ad_role_applies_only_from_first_own_login(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory
        self._enable_ad()
        self.login("vera")
        with mock.patch.object(Directory, "check_account", return_value=self._ldap_user("boss", role="admin", name="Chefin")):
            self.c.post("/theke/ad-konto", data={"username": "boss"})
        self.assertEqual(User.query.filter_by(username="boss").one().role, "reader")

    def test_takeover_twice_is_harmless(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory
        self._enable_ad()
        self.login("vera")
        with mock.patch.object(Directory, "check_account", return_value=self._ldap_user("amueller")):
            self.c.post("/theke/ad-konto", data={"username": "amueller"})
            r = self.c.post("/theke/ad-konto", data={"username": "amueller"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(User.query.filter_by(username="amueller").count(), 1)

    def test_exact_username_needs_no_ad_query(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory
        self._enable_ad()
        self.login("vera")
        with mock.patch.object(Directory, "search_users") as srch:
            self.c.get("/theke?modus=ausgabe&benutzer=mia")
        srch.assert_not_called()

    def test_expired_account_is_refused_on_takeover(self):
        from assetlotse import ldap_auth
        self.assertTrue(ldap_auth._expired("130000000000000000"))
        self.assertFalse(ldap_auth._expired("0"))
        self.assertFalse(ldap_auth._expired("9223372036854775807"))
        self.assertFalse(ldap_auth._expired(str(ldap_auth._filetime_now() + 10**12)))
        self.assertFalse(ldap_auth._is_person_account({}, "PC01$"))

    def test_unique_local_match_is_selected_without_ad(self):
        self.login("vera")
        html = self.c.get("/theke?modus=ausgabe&benutzer=ia").get_data(as_text=True)
        self.assertIn("(mia)", html)                # selected directly


class DeskStockSearchTests(Base):
    def setUp(self):
        super().setUp()
        self.a1 = self.laptop(secret="")
        self.a2 = Asset(name="Headset Jabra", category="Audio", quantity=2, group_id=self.it.id)
        self.a3 = Asset(name="Headset fremd", category="Audio", quantity=1, group_id=self.hr.id)
        self.a4 = Asset(name="Beamer", category="Beamer", quantity=1, group_id=None)
        db.session.add_all([self.a2, self.a3, self.a4])
        db.session.commit()
        db.session.add(Loan(asset_id=self.a4.id, user_id=self.vera.id, due_at=None))
        db.session.commit()

    def test_search_by_text_and_category_only_own_stock(self):
        self.login("vera")
        html = self.c.get("/theke?modus=ausgabe&benutzer=mia&suche=headset").get_data(as_text=True)
        self.assertIn("Headset Jabra", html)
        self.assertNotIn("Headset fremd", html)           # other group: vera cannot issue it
        html = self.c.get("/theke?modus=ausgabe&benutzer=mia&kategorie=Laptop").get_data(as_text=True)
        self.assertIn("Laptop Dell", html)
        self.assertNotIn("Headset Jabra", html)

    def test_only_available_by_default(self):
        self.login("vera")
        html = self.c.get("/theke?modus=ausgabe&benutzer=mia&suche=beamer").get_data(as_text=True)
        self.assertIn("Nichts gefunden.", html)
        html = self.c.get("/theke?modus=ausgabe&benutzer=mia&suche=beamer&frei=0").get_data(as_text=True)
        self.assertIn(">Beamer<", html)

    def test_issue_from_search_keeps_search(self):
        self.login("vera")
        r = self.c.post("/theke", data={"modus": "ausgabe", "benutzer": "mia", "asset_id": self.a2.id,
                                        "suche": "headset", "kategorie": "Audio", "frei": "1"})
        self.assertEqual(Loan.query.filter_by(user_id=self.mia.id).one().asset_id, self.a2.id)
        loc = r.headers["Location"]
        for part in ("benutzer=mia", "suche=headset", "kategorie=Audio"):
            self.assertIn(part, loc)

    def test_cannot_issue_foreign_group_via_search_post(self):
        self.login("vera")
        self.assertEqual(self.c.post("/theke", data={"modus": "ausgabe", "benutzer": "mia",
                                                     "asset_id": self.a3.id}).status_code, 403)

    def test_without_search_no_results_panel(self):
        self.login("vera")
        html = self.c.get("/theke?modus=ausgabe&benutzer=mia").get_data(as_text=True)
        self.assertIn("Im Bestand suchen", html)
        self.assertNotIn("Nichts gefunden.", html)


class ReviewRound2Tests(DeskStockSearchTests):
    """Findings from the second review round of the desk."""

    def test_scan_line_keeps_focus_after_issuing_from_search(self):
        self.login("vera")
        html = self.c.get("/theke?modus=ausgabe&benutzer=mia&suche=headset").get_data(as_text=True)
        self.assertRegex(html, r'id="desk-code"[^>]*autofocus')
        html = self.c.get("/theke?modus=ausgabe&benutzer=mia&suche=headset&fokus=suche").get_data(as_text=True)
        self.assertNotRegex(html, r'id="desk-code"[^>]*autofocus')
        # the scan form carries the search along
        self.assertIn('<input type="hidden" name="suche" value="headset">', html)

    def test_search_only_shows_items_the_person_may_get(self):
        self.login("admin")
        hans = self.hans                                    # group Personal
        html = self.c.get(f"/theke?modus=ausgabe&benutzer={hans.username}&suche=headset").get_data(as_text=True)
        self.assertIn("Headset fremd", html)
        self.assertNotIn("Headset Jabra", html)             # group IT – hans may not get it

    def test_categories_limited_to_own_stock(self):
        db.session.add(Asset(name="Geheim", category="HR-Spezial", group_id=self.hr.id))
        db.session.commit()
        self.login("vera")
        self.assertNotIn("HR-Spezial", self.c.get("/theke?modus=ausgabe&benutzer=mia").get_data(as_text=True))
        self.assertNotIn("HR-Spezial", self.c.get("/gegenstaende/neu").get_data(as_text=True))

    def test_contacts_are_no_accounts(self):
        from assetlotse import ldap_auth
        self.assertFalse(ldap_auth._is_person_account({"objectClass": ["top", "person", "contact"]}, "kontakt"))
        self.assertFalse(ldap_auth._is_person_account({"objectClass": ["top", "organizationalUnit"]}, "ou"))
        self.assertTrue(ldap_auth._is_person_account({"objectClass": ["top", "inetOrgPerson"]}, "anna"))
        self.assertTrue(ldap_auth._is_person_account({}, "anna"))

    def test_concurrent_takeover_does_not_crash(self):
        from unittest import mock
        from assetlotse.ldap_auth import Directory, LDAPUser
        from assetlotse.views import main as main_view
        for k, v in AD_CFG.items():
            set_setting(k, v)
        set_setting("ldap_enabled", "1")
        db.session.commit()
        info = LDAPUser(username="race", dn="CN=Race,DC=x", display_name="Race", role="reader")
        orig = main_view.sync_ldap_user

        def sync_with_race(i, existing):
            # a parallel click creates the account right now (own connection)
            with db.engine.begin() as conn:
                conn.execute(User.__table__.insert().values(username="race", role="reader", auth_source="ldap",
                                                            active=True, email_notifications=True, self_registered=False,
                                                            email_verified=True, pending_approval=False,
                                                            totp_enabled=False, totp_last_step=0, auth_epoch=0, language=""))
            return orig(i, existing)
        self.login("vera")
        with mock.patch.object(Directory, "check_account", return_value=info), \
                mock.patch.object(main_view, "sync_ldap_user", side_effect=sync_with_race):
            r = self.c.post("/theke/ad-konto", data={"username": "race"})
        self.assertEqual(r.status_code, 302)


class MultipleSelectionTests(Base):
    """2.12.0: tick items in the inventory list – print labels for them or change some fields of all at once."""

    def _items(self):
        a = self.laptop(secret="")
        b = self.laptop(secret="", name="Zweiter")
        c = Asset(name="Fremd", category="Laptop", group_id=self.hr.id, inventory_no="HR-1")
        db.session.add(c)
        db.session.commit()
        return a, b, c

    def test_list_has_ticks_only_for_managed_items(self):
        a, b, c = self._items()
        self.login("vera")
        html = self.c.get("/gegenstaende").get_data(as_text=True)
        self.assertIn(f'data-pick value="{a.id}"', html)
        self.assertIn(f'data-pick value="{b.id}"', html)
        self.assertNotIn(f'data-pick value="{c.id}"', html)   # visible, but managed by another group
        self.assertIn("data-pick-page", html)
        self.assertIn('id="bulk-dlg"', html)
        self.assertIn('id="pick-label-dlg"', html)
        self.assertIn('data-pick-all-url="/gegenstaende/auswahl"', html)
        self.assertNotIn("Fremd</option>", html)                  # suggestions are not part of the page
        self.login("mia")
        html = self.c.get("/gegenstaende").get_data(as_text=True)
        self.assertNotIn("data-pick", html)
        self.assertNotIn("bulk-dlg", html)

    def test_parse_pick(self):
        from assetlotse.views.assets import MAX_PICK, parse_pick
        self.assertEqual(parse_pick("3, 1,3,x,-2,0,,1e3, 7"), [3, 1, 7])
        self.assertEqual(parse_pick(None), [])
        self.assertEqual(len(parse_pick(",".join(map(str, range(1, 2000))))), MAX_PICK)

    def test_select_all_matches_and_suggestions(self):
        a, b, c = self._items()
        self.login("vera")
        r = self.c.get("/gegenstaende/auswahl?kategorie=Laptop")
        self.assertEqual(r.get_json(), {"ids": sorted([a.id, b.id]), "more": False})   # never another group's item
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        data = self.c.get("/gegenstaende/werte").get_json()
        self.assertEqual(data["name"], ["Laptop Dell", "Zweiter"])
        self.assertEqual(data["category"], ["Laptop"])
        self.login("mia")
        self.assertEqual(self.c.get("/gegenstaende/auswahl").status_code, 403)
        self.assertEqual(self.c.get("/gegenstaende/werte").status_code, 403)

    def test_labels_for_ticked_items(self):
        a, b, c = self._items()
        self.login("vera")
        r = self.c.get(f"/gegenstaende/etiketten?auswahl={b.id},{c.id},abc&anzahl=2")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(html.count('<div class="label"><svg'), 2)    # only b (c: another group), twice
        self.assertNotIn("Fremd", html)
        self.assertIn(f'href="/gegenstaende/etiketten.pdf?auswahl={b.id},{c.id}&amp;anzahl=2"', html)
        pdf = self.c.get(f"/gegenstaende/etiketten.pdf?auswahl={b.id},{c.id}&anzahl=2").data
        self.assertIn(b"/Type /Pages /Count 2", pdf)
        r = self.c.get(f"/gegenstaende/etiketten?auswahl={c.id}", follow_redirects=True)
        self.assertIn("Keine Gegenstände für Etiketten", r.get_data(as_text=True))
        r = self.c.get("/gegenstaende/etiketten?auswahl=", follow_redirects=True)
        self.assertIn("Keine Gegenstände für Etiketten", r.get_data(as_text=True))

    def test_edit_together(self):
        a, b, c = self._items()
        a.manufacturer, a.serial_number = "Dell", "SN-A"
        db.session.commit()
        self.login("vera")
        r = self.c.post("/gegenstaende/sammelbearbeitung?kategorie=Laptop",
                        data={"ids": f"{a.id},{b.id},{c.id}", "name": " Desktop ", "category": "Desktop",
                              "manufacturer": "", "model": "OptiPlex", "group_id": "allgemein", "location": ""})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/gegenstaende?kategorie=Laptop"))
        for x in (a, b):
            db.session.refresh(x)
            self.assertEqual((x.name, x.category, x.model, x.group_id), ("Desktop", "Desktop", "OptiPlex", None))
        self.assertEqual(a.manufacturer, "Dell")                  # empty field: unchanged
        self.assertEqual(a.serial_number, "SN-A")
        db.session.refresh(c)
        self.assertEqual((c.name, c.group_id), ("Fremd", self.hr.id))   # another group's item stays untouched
        html = self.c.get("/gegenstaende").get_data(as_text=True)
        self.assertIn("2 Gegenstände geändert", html)
        self.assertIn("1 ausgewählter Gegenstand wurde übersprungen", html)

    def test_edit_together_rules(self):
        a, b, c = self._items()
        self.login("vera")
        url = "/gegenstaende/sammelbearbeitung"
        # a group this person does not manage
        self.assertEqual(self.c.post(url, data={"ids": str(a.id), "group_id": str(self.hr.id)}).status_code, 403)
        self.assertEqual(self.c.post(url, data={"ids": str(a.id), "group_id": "x"}).status_code, 403)
        db.session.refresh(a)
        self.assertEqual(a.group_id, self.it.id)
        # nothing filled in / nothing ticked
        r = self.c.post(url, data={"ids": str(a.id)}, follow_redirects=True)
        self.assertIn("Nichts zu ändern", r.get_data(as_text=True))
        r = self.c.post(url, data={"ids": "", "name": "X"}, follow_redirects=True)
        self.assertIn("Keine Gegenstände ausgewählt", r.get_data(as_text=True))
        # the same values again: nothing changed
        r = self.c.post(url, data={"ids": str(a.id), "name": a.name}, follow_redirects=True)
        self.assertIn("hatten diese Werte bereits", r.get_data(as_text=True))
        # location list: only listed locations
        from assetlotse.models import Location
        db.session.add(Location(name="Regal 1"))
        db.session.commit()
        r = self.c.post(url, data={"ids": str(a.id), "location": "Keller"}, follow_redirects=True)
        self.assertIn("Standort „Keller“", r.get_data(as_text=True))
        self.c.post(url, data={"ids": str(a.id), "location": "regal 1"})
        db.session.refresh(a)
        self.assertEqual(a.location, "Regal 1")
        # readers may not
        self.login("mia")
        self.assertEqual(self.c.post(url, data={"ids": str(a.id), "name": "X"}).status_code, 403)

    def test_edit_together_keeps_the_group_of_items_with_hidden_secrets(self):
        """As in the single form: a manager without access to the keys must not move such an item into a group
        whose keys they may see."""
        general = self.laptop(group_id=None)                     # key, group "General": admins only
        plain = self.laptop(secret="", group_id=None)
        self.login("vera")
        self.c.post("/gegenstaende/sammelbearbeitung",
                    data={"ids": f"{general.id},{plain.id}", "group_id": str(self.it.id), "category": "Neu"})
        db.session.refresh(general)
        db.session.refresh(plain)
        self.assertEqual((general.group_id, general.category), (None, "Neu"))
        self.assertEqual(plain.group_id, self.it.id)
        html = self.c.get("/gegenstaende").get_data(as_text=True)
        self.assertIn("1 Gegenstand behält seine Gruppe", html)

    def test_csrf_protects_edit_together(self):
        a, b, c = self._items()
        self.login("vera")
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.assertEqual(self.c.post("/gegenstaende/sammelbearbeitung",
                                     data={"ids": str(a.id), "name": "X"}).status_code, 400)
        db.session.refresh(a)
        self.assertEqual(a.name, "Laptop Dell")

    def test_edit_together_returns_to_the_same_page_and_sorting(self):
        a, b, c = self._items()
        self.login("vera")
        html = self.c.get("/gegenstaende?sort=inventory&kategorie=Laptop").get_data(as_text=True)
        self.assertIn('action="/gegenstaende/sammelbearbeitung?sort=inventory&amp;kategorie=Laptop"', html)
        r = self.c.post("/gegenstaende/sammelbearbeitung?sort=inventory&seite=2&kategorie=Laptop",
                        data={"ids": str(a.id), "model": "X"})
        self.assertTrue(r.headers["Location"].endswith("/gegenstaende?kategorie=Laptop&sort=inventory&seite=2"))
        r = self.c.post("/gegenstaende/sammelbearbeitung?sort=javascript&seite=x",
                        data={"ids": str(a.id), "model": "Y"})
        self.assertTrue(r.headers["Location"].endswith("/gegenstaende"))      # unknown values are dropped

    def test_only_kept_groups_is_not_reported_as_unchanged(self):
        general = self.laptop(group_id=None)
        self.login("vera")
        r = self.c.post("/gegenstaende/sammelbearbeitung", data={"ids": str(general.id), "group_id": str(self.it.id)},
                        follow_redirects=True)
        html = r.get_data(as_text=True)
        self.assertIn("behält seine Gruppe, weil er vertrauliche Angaben enthält", html)
        self.assertNotIn("hatten diese Werte bereits", html)
