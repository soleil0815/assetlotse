"""Record of processing activities (Art. 30(1) GDPR) for this installation (2.13.0).

Administrators open it under Administration → Privacy, complete what only the organization knows (controller, data
protection officer, own measures …) and print it for the management or the data protection officer.

* What the program does itself – stored data, retention, recipients, security measures – is written from the current
  settings every time the page is opened. It is never stored, so the document always matches the installation.
* What the organization enters is stored in the settings ``record_*`` (FIELDS). Three fields start with a suggestion
  from the program; it is marked as such until the form has been saved once. From then on exactly what was saved
  applies – also an empty field.
* Empty fields appear in the print as blank lines to fill in by hand.

Whoever changes what personal data the program stores, how long it is kept or who receives it, changes this file, the
help topic "privacy" and the README section as well (tests/test_privacy_record.py checks that every table with
personal data is described here).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .i18n import LazyString, _, _l, _n
from .models import DEFAULT_SETTINGS, Setting, db, get_bool, get_int, get_setting, set_setting

LONG, SHORT = 4000, 200      # characters per field


@dataclass(frozen=True)
class Field:
    key: str
    label: LazyString
    hint: LazyString | None = None
    long: bool = True
    required: bool = False                         # named in the list of open points while empty
    suggestion: Callable[[], str] | None = None


def _purposes() -> str:
    return _("Management of work equipment: recording the items, issuing them to people and taking them back, "
             "proof of whereabouts, reminders before the return date and overdue notices.") + (
        " " + _("In addition, confidential details of items (e.g. recovery keys of encrypted drives) are kept so that "
                "authorised people can restore access."))


def _legal_basis() -> str:
    return _("Employees: Art. 6(1)(b) GDPR (performance of the employment contract – provision of work equipment) and "
             "Art. 6(1)(f) GDPR (legitimate interest in the proof of whereabouts, the protection of property and "
             "IT security).\nPublic bodies: Art. 6(1)(e) GDPR in conjunction with the applicable national or state law "
             "instead of Art. 6(1)(f) GDPR.")


def _dpia() -> str:
    return _("Preliminary assessment: no high risk to the persons concerned is expected – no special categories of "
             "personal data, no profiling, no automated decisions, limited group of people. On this basis a data "
             "protection impact assessment (Art. 35 GDPR) is not considered necessary.")


FIELDS: tuple[Field, ...] = (
    Field("record_controller", _l("Controller"),
          _l("Name, address, phone and email of the organization (Art. 4(7) GDPR)."), required=True),
    Field("record_representative", _l("Represented by"), _l("Management, e.g. managing director or director."),
          long=False),
    Field("record_department", _l("Responsible department and contact person"),
          _l("Who looks after AssetLotse and answers questions about it?"), required=True),
    Field("record_dpo", _l("Data protection officer"), _l("Name and contact details; if none is appointed, say so."),
          required=True),
    Field("record_number", _l("Reference number"), _l("Number in your own register, if there is one."), long=False),
    Field("record_since", _l("In use since"), None, long=False),
    Field("record_purposes", _l("Purposes of the processing"), None, required=True, suggestion=_purposes),
    Field("record_legal_basis", _l("Legal basis"),
          _l("Delete what does not apply – your data protection officer decides."), required=True,
          suggestion=_legal_basis),
    Field("record_subjects", _l("Further groups of people"),
          _l("Only if other people than those named by the program receive items, e.g. guests, students or service providers.")),
    Field("record_processors", _l("Operation of the server and processors"),
          _l("Where is the server and who operates it? If it is an external provider (hosting, IT service, mail "
             "provider): name and date of the data processing agreement (Art. 28 GDPR)."), required=True),
    Field("record_transfers", _l("Transfers to third countries"),
          _l("Only if a provider you use processes data outside the EU/EEA: country and safeguards.")),
    Field("record_measures", _l("Own technical and organizational measures"),
          _l("What the program cannot know: access to the server room, encryption of the server disks and of external "
             "copies of the backups, who has administrator rights, instruction of the staff."), required=True),
    Field("record_dpia", _l("Data protection impact assessment"),
          _l("The assessment is up to you – adapt the suggestion or refer to your own document."), required=True,
          suggestion=_dpia),
    Field("record_council", _l("Involvement of the staff or works council"),
          _l("Date and result, e.g. works agreement; or “not applicable”.")),
    Field("record_notes", _l("Remarks"), None),
)


# ---------------------------------------------------------------- entered by the organization

def saved() -> bool:
    return bool(get_setting("record_updated_at"))


def updated_at() -> datetime | None:
    try:
        return datetime.fromisoformat(get_setting("record_updated_at"))
    except ValueError:
        return None


def values() -> dict[str, str]:
    """Current text of every field; before the first save the suggestions of the program."""
    first = not saved()
    return {f.key: f.suggestion() if first and f.suggestion else get_setting(f.key) for f in FIELDS}


def save(form: dict[str, Any], now: datetime | None = None) -> bool:
    """Store the form (not committed). Returns whether anything changed."""
    changed = not saved()
    for f in FIELDS:
        # browsers send CRLF but count a line break as one character (maxlength)
        text = str(form.get(f.key) or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not f.long:
            text = " ".join(text.split())
        text = text[:LONG if f.long else SHORT]
        if text != get_setting(f.key):
            changed = True
        if text != get_setting(f.key) or db.session.get(Setting, f.key) is None:
            set_setting(f.key, text)
    if changed:
        set_setting("record_updated_at", (now or datetime.now()).replace(microsecond=0).isoformat())
    return changed


# ---------------------------------------------------------------- written by the program

def _months(n: int) -> str:
    return _n("{n} month", "{n} months", n)


def _days(n: int) -> str:
    return _n("{n} day", "{n} days", n)


@dataclass(frozen=True)
class DataRow:
    title: str
    data: str
    deletion: str
    tables: tuple[str, ...] = ()        # database tables described by this row


def data_rows() -> list[DataRow]:
    """Categories of personal data with their retention – only what this installation can store."""
    from . import ad_cache, applog, backup
    from .ldap_auth import ldap_enabled
    from .retention import retention_months
    months = retention_months()
    period = (_("{period} after the return; loans still running are kept.", period=_months(months)) if months else
              _("Not limited at present – completed loans are kept until the account or the item is deleted."))
    log_period = _("After {period}.", period=_months(months)) if months else _("Not limited at present.")
    account = _("Name, username, email address, role, groups, language and notification setting, creation and last "
                "sign-in; for local accounts the password as a salted hash.")
    if ldap_enabled():
        account += " " + _("For Active Directory accounts also the directory path and the fixed directory ID, but "
                           "never the password.")
    rows = [
        DataRow(_("User accounts"), account,
                _("When an administrator deletes the account; its completed loans are deleted with it. Entries in the "
                  "logs named below stay until their own period ends."),
                ("users", "user_groups")),
        DataRow(_("Loans"), _("Who had which item from when to when, return date, extensions, who issued it and who took "
                              "it back, optional note."), period, ("loans",)),
        DataRow(_("Items"), _("Free-text fields (name, description, location) can contain a reference to a person if "
                              "someone enters it there; who created the entry."),
                _("When the item is deleted or the entry is changed."), ("assets",)),
        DataRow(_("Log of confidential details"), _("Who viewed, changed or deleted the confidential details of which "
                                                    "item and when."), log_period, ("secret_access",)),
        DataRow(_("Email log"), _("Recipient address, subject, time and result of the messages sent by the program – "
                                  "not their text."),
                log_period + (" " + _("Entries of loans still running are kept.") if months else ""), ("mail_log",)),
        DataRow(_("Sign-ins"), _("Current sign-ins with start and last use (without IP address and browser); failed "
                                 "attempts with username and IP address."),
                _("Sign-ins when signing out, at the latest after {idle} without use; failed attempts after one day.",
                  idle=_days(14)), ("user_sessions", "login_attempts")),
        DataRow(_("Two-factor authentication and passkeys"), _("Only for people who set it up: encrypted secret of the "
                                                               "authenticator app, hashed recovery codes, public keys "
                                                               "of security keys and passkeys with name, creation and "
                                                               "last use. Fingerprint and face never leave the "
                                                               "person's device."),
                _("When the person or an administrator removes it, or with the account."), ("webauthn_credentials",)),
    ]
    if ad_cache.enabled():
        rows.append(DataRow(_("People from Active Directory"),
                            _("Username, name and email address of everyone who may sign in under the AD rules – even if "
                              "they never use the program (for the search at the issue desk)."),
                            _("Replaced at every synchronisation (interval: {hours}); people who are no longer "
                              "authorised are removed.",
                              hours=_n("{n} hour", "{n} hours", int(ad_cache.interval().total_seconds() // 3600))),
                            ("directory_people",)))
    if get_setting("registration_mode") != "off":
        rows.append(DataRow(_("Self-registration"), _("Name, username and email address entered by the person."),
                            _("Unconfirmed registrations after {days}, otherwise like user accounts.", days=_days(7))))
    rows.append(DataRow(_("Program log"), _("Technical messages; they can contain usernames and IP addresses."),
                        _("Continuously: at most about {size} MB, the oldest lines are dropped. The output of the "
                          "container follows the rules of the server.", size=2 * applog.MAX_BYTES // 1_000_000)))
    if backup.supported():
        if get_bool("backup_enabled"):
            text = _("Daily backups after about {days}; backups made by hand, before a restore and before an update "
                     "after at most {other}. The newest backup always stays.",
                     days=_days(backup.keep_count()), other=_days(backup.OTHER_MAX_DAYS))
        else:
            text = _("Automatic backup is switched off: the newest {n} backups made by hand are kept, backups before an "
                     "update at most {other}.", n=backup.keep_count(), other=_days(backup.OTHER_MAX_DAYS))
        rows.append(DataRow(_("Backups"), _("Copy of the whole database, including data deleted in the meantime."), text))
    return rows


def subjects() -> list[str]:
    from . import ad_cache
    out = [_("Employees and other people to whom items are issued"),
           _("Managers and administrators of the program")]
    if ad_cache.enabled():
        out.append(_("People from Active Directory who may sign in under the AD rules"))
    if get_setting("registration_mode") != "off":
        out.append(_("People who register themselves"))
    return out


def recipients() -> list[str]:
    from .ldap_auth import ldap_enabled
    from .mailer import mail_active
    visibility = get_setting("catalog_visibility")
    out = [_("Administrators: all data in the program, except passwords and two-factor secrets."),
           _("Managers: name, username and email address of all users (search at the issue desk); loans only for the items "
             "they manage; confidential details only for items of their own groups."),
           _("Staff members: their own data and loans; confidential details only of an item issued to them and only if "
             "this has been allowed for the item.") + " " + (
               _("In the inventory they see whether an item is issued, but not to whom.")
               if visibility in ("groups", "all") else _("They do not see the inventory."))]
    if mail_active():
        out.append(_("Mail server {host}: recipient address and text of the notifications.", host=get_setting("smtp_host")))
    if ldap_enabled():
        out.append(_("Active Directory server {host}: username and password at sign-in, to check them.",
                     host=get_setting("ldap_server")))
    return out


def transfers() -> list[str]:
    from .updatecheck import enabled as update_check
    out = [_("The program itself does not transfer any data of the users to third countries. Fonts, scripts and images "
             "come from the program's own server, there is no tracking and no analytics service.")]
    if update_check():
        out.append(_("Once a day the server asks GitHub (USA) for the newest version. GitHub sees the IP address of the "
                     "server, but no data of the users."))
    return out


def _hours_text(value: str) -> str:
    from .i18n import get_locale
    text = f"{float(value):g}"          # "12" or "0.5"
    return _("{n} hour" if text == "1" else "{n} hours", n=text.replace(".", ",") if get_locale() == "de" else text)


def _idle_text() -> str:
    from . import idle
    everyone = get_setting("session_idle_hours", idle.env_default())
    parts = [_("for everyone after {hours}", hours=_hours_text(everyone))] if float(everyone or 0) > 0 else []
    for key, label in (("session_idle_hours_admin", _l("for administrators after {hours}")),
                       ("session_idle_hours_external", _l("for access from outside after {hours}"))):
        value = get_setting(key)
        if value and float(value) > 0:
            parts.append(_(label.msg, hours=_hours_text(value)))
    if not parts:
        return _("Switched off; an unused sign-in expires after {days}.", days=_days(14))
    return _("Without activity: {list}.", list=", ".join(parts))


def _ldap_encrypted() -> bool:
    return (get_setting("ldap_security") in ("starttls", "ldaps")
            or get_setting("ldap_server").strip().lower().startswith("ldaps://"))


def measures(https: bool) -> list[tuple[str, str]]:
    """Technical measures of the program under the current settings. https: was this page opened over HTTPS?"""
    from . import backup, lockout, twofa
    from .ldap_auth import ldap_enabled
    from .mailer import mail_active
    required = {"all": _("Mandatory for all users"), "managers": _("Mandatory for managers and administrators"),
                "admins": _("Mandatory for administrators")}.get(get_setting("mfa_policy"), _("Voluntary for everyone"))
    if get_setting("mfa_policy") in ("all", "managers", "admins"):
        required += {"optional": _(" when accessing from outside; voluntary on the internal network"),
                     "skip": _(" when accessing from outside; not requested on the internal network")}.get(
                         twofa.internal_mode(), "")
    transport = [_("Browser: {state}", state=_("encrypted (HTTPS)") if https else _("not encrypted (HTTP)"))]
    if mail_active():
        transport.append(_("Mail server: {state}", state=_("not encrypted") if get_setting("smtp_security") == "none"
                           else _("encrypted (TLS)")))
    if ldap_enabled():
        transport.append(_("Active Directory: {state}", state=_("encrypted (TLS)") if _ldap_encrypted()
                           else _("not encrypted")))
    out = [
        (_("Access rights"), _("Three roles (staff member, manager, administrator); managers are limited to general "
                               "items and those of their groups unless they are given the entire inventory.")),
        (_("Passwords"), _("Stored only as a salted hash; sign-in is locked for {minutes} minutes after {n} failed "
                           "attempts.", minutes=int(lockout.WINDOW.total_seconds() // 60), n=lockout.MAX_FAILS)),
        (_("Two-factor authentication"), required + ". " + _("Authenticator app, security key or passkey.")),
        (_("Automatic sign-out"), _idle_text()),
        (_("Encryption in transit"), "; ".join(transport) + "."),
        (_("Encryption in the database"), _("Confidential details of items, two-factor secrets and the passwords of the "
                                            "AD service account and the mail server are encrypted; the key is kept "
                                            "outside the database. The other data and the backups are not encrypted by "
                                            "the program.")),
        (_("Traceability"), _("Every access to confidential details is logged with person and time; loans show who issued "
                              "and who took back.")),
    ]
    if backup.supported():
        out.append((_("Availability"), _("Daily automatic backup with check, restore in the program.")
                    if get_bool("backup_enabled") else _("Backups by hand; the daily automatic backup is switched off.")))
    out.append((_("Data minimisation"), _("Automatic deletion after the retention period; only technically necessary "
                                          "cookies.") if get_int("retention_months", 12) > 0 else
                _("Only technically necessary cookies; the automatic deletion is switched off.")))
    return out


def rights() -> list[str]:
    out = [_("Access: staff members see their own details under “My profile” and their loans under “My items”; "
             "administrators can provide the rest."),
           _("Rectification and erasure: by an administrator in the user management. An account can be deleted as soon "
             "as nothing is issued to it any more.")]
    url = get_setting("privacy_url")
    out.append(_("Information for the persons concerned (Art. 13 GDPR): privacy policy at {url}, linked on the sign-in page.",
                 url=url) if url else
               _("Information for the persons concerned (Art. 13 GDPR): no privacy policy is linked in the program."))
    return out


@dataclass(frozen=True)
class OpenPoint:
    text: str
    endpoint: str = ""          # page where it can be changed
    anchor: str = ""


def open_points(https: bool) -> list[OpenPoint]:
    """What should be looked at before the document is handed over (only on the form page, never printed)."""
    from . import backup
    from .ldap_auth import ldap_enabled
    from .mailer import mail_active
    current = values()
    out = [OpenPoint(_("“{field}” is still empty.", field=f.label), anchor=f.key.replace("_", "-"))
           for f in FIELDS if f.required and not current[f.key]]
    if get_int("retention_months", 12) <= 0:
        out.append(OpenPoint(_("Completed loans are never deleted. A period (e.g. 12 months) is recommended."),
                             "admin.settings", "datenschutz"))
    if not get_setting("privacy_url"):
        out.append(OpenPoint(_("No privacy policy is linked."), "admin.settings", "datenschutz"))
    if not https:
        out.append(OpenPoint(_("You opened this page without HTTPS – the document says so. If AssetLotse has an HTTPS "
                               "address, open the page there.")))
    if mail_active() and get_setting("smtp_security") == "none":
        out.append(OpenPoint(_("The connection to the mail server is not encrypted."), "admin.email"))
    if ldap_enabled() and not _ldap_encrypted():
        out.append(OpenPoint(_("The connection to Active Directory is not encrypted."), "admin.ldap"))
    if (get_setting("mfa_policy") or "optional") == "optional":
        out.append(OpenPoint(_("Two-factor authentication is not mandatory for anyone, not even for administrators."),
                             "admin.settings", "sicherheit"))
    if backup.supported() and not get_bool("backup_enabled"):
        out.append(OpenPoint(_("The daily automatic backup is switched off."), "admin.backups"))
    return out


def context(https: bool) -> dict[str, Any]:
    """Everything the form page and the print page show."""
    return {"fields": {f.key: f for f in FIELDS}, "values": values(), "first": not saved(), "updated_at": updated_at(),
            "data_rows": data_rows(), "subjects": subjects(), "recipients": recipients(), "transfers": transfers(),
            "measures": measures(https), "rights": rights(), "long": LONG, "short": SHORT}


assert all(f.key in DEFAULT_SETTINGS for f in FIELDS)     # classified for the diagnostic package (tests/test_diagnose.py)
