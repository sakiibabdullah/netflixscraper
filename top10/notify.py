"""E-mail: failure alerts and the optional daily summary (SMTP)."""

from __future__ import annotations

import html
import logging
import smtplib
import ssl
from collections.abc import Callable
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from top10.dates import fmt_date
from top10.logging_utils import mask_email, redact
from top10.models import as_utc
from top10.ranking import LIST_LABELS, RankedEntry
from top10.settings import Settings

log = logging.getLogger(__name__)

SMTPFactory = Callable[..., smtplib.SMTP]


def smtp_configured(s: Settings) -> bool:
    return bool(s.mail_smtp_host and s.mail_user and s.alert_to)


def send_email(
    s: Settings,
    subject: str,
    text: str,
    html_body: str | None = None,
    *,
    smtp_factory: SMTPFactory | None = None,
) -> bool:
    """Send one e-mail to ALERT_TO. Returns False (and logs) instead of raising."""
    if not smtp_configured(s):
        log.warning("SMTP not configured (MAIL_SMTP_HOST/MAIL_USER/ALERT_TO); e-mail not sent")
        return False
    secrets = s.secret_values()
    msg = EmailMessage()
    msg["Subject"] = redact(subject, secrets) if secrets else subject
    msg["From"] = f"Netflix Top 10 Tracker <{s.mail_user}>"
    msg["To"] = s.alert_to
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="top10.local")
    msg.set_content(_scrub(text, secrets))
    if html_body:
        msg.add_alternative(_scrub(html_body, secrets), subtype="html")
    port = s.mail_smtp_port
    try:
        if smtp_factory is None:
            ctx = ssl.create_default_context()
            if port == 465:
                conn = smtplib.SMTP_SSL(s.mail_smtp_host, port, context=ctx, timeout=30)
            else:
                conn = smtplib.SMTP(s.mail_smtp_host, port, timeout=30)
        else:
            conn = smtp_factory(s.mail_smtp_host, port)
        with conn as smtp:
            if port != 465:
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            smtp.login(s.mail_user, s.mail_app_password.get_secret_value())
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        log.error("Could not send e-mail %r: %s", subject, exc)
        return False
    log.info("E-mail sent to %s: %s", mask_email(s.alert_to), subject)
    return True


def _scrub(text: str, secrets: list[str]) -> str:
    # do not mask e-mail addresses in mail bodies, only drop secrets
    for v in secrets:
        if v and len(v) >= 3:
            text = text.replace(v, "***")
    return text


# ------------------------------------------------------------------ alerts


def failure_alert(
    s: Settings,
    reason: str,
    debug_path: str | None,
    started_at: datetime,
    last_success: datetime | None,
    *,
    smtp_factory: SMTPFactory | None = None,
) -> bool:
    when = as_utc(started_at).astimezone(s.tz).strftime("%Y-%m-%d %H:%M %Z")
    last = (
        as_utc(last_success).astimezone(s.tz).strftime("%Y-%m-%d %H:%M %Z")
        if last_success
        else "never"
    )
    lines = [
        f"The Netflix Top 10 collection run started at {when} failed.",
        "",
        f"Reason: {reason}",
        "",
        f"Last successful update: {last}",
    ]
    if debug_path:
        lines += ["", f"Screenshot and page HTML were saved to: {debug_path}"]
    lines += [
        "",
        "The collector does not retry a failed login on the same day, to avoid locking the "
        "account. If Netflix showed a captcha, log in once in a normal browser, then run "
        "'python -m top10 login-test' (or wait for tomorrow's run).",
    ]
    if s.site_url:
        lines += ["", f"Runs: {s.site_url.rstrip('/')}/runs"]
    return send_email(
        s,
        f"[Top 10] Collection failed: {reason[:80]}",
        "\n".join(lines),
        smtp_factory=smtp_factory,
    )


# ----------------------------------------------------------- daily summary


def summary_text(day: date, lists: dict[str, list[RankedEntry]]) -> str:
    out = [f"Netflix US Top 10 - {fmt_date(day, '%A, %B %-d, %Y')}", ""]
    for list_type, entries in lists.items():
        out.append(LIST_LABELS[list_type])
        for e in entries:
            out.append(f"{e.rank:>2}. {e.name}  {e.arrow}".rstrip())
        out.append("")
    return "\n".join(out)


def summary_html(day: date, lists: dict[str, list[RankedEntry]], site_url: str = "") -> str:
    colors = {"new": "#b8860b", "up": "#1a7f37", "down": "#c62828", "same": "#777"}
    parts = [
        "<div style='font-family:Arial,sans-serif;max-width:560px'>",
        "<h2 style='margin:0 0 12px'>Netflix US Top 10 &middot; "
        f"{fmt_date(day, '%b %-d, %Y')}</h2>",
    ]
    for list_type, entries in lists.items():
        parts.append(f"<h3 style='margin:16px 0 6px'>{LIST_LABELS[list_type]}</h3>")
        parts.append("<table style='border-collapse:collapse;width:100%'>")
        for e in entries:
            color = colors.get(e.change or "", "#777")
            parts.append(
                "<tr>"
                f"<td style='padding:3px 8px;text-align:right;font-weight:bold'>{e.rank}</td>"
                f"<td style='padding:3px 8px'>{html.escape(e.name)}</td>"
                f"<td style='padding:3px 8px;color:{color};font-weight:bold'>"
                f"{html.escape(e.arrow)}</td></tr>"
            )
        parts.append("</table>")
    if site_url:
        url = f"{site_url.rstrip('/')}/date/{day.isoformat()}"
        parts.append(f"<p><a href='{html.escape(url)}'>Open on the website</a></p>")
    parts.append("</div>")
    return "".join(parts)


def daily_summary(
    s: Settings,
    day: date,
    lists: dict[str, list[RankedEntry]],
    *,
    smtp_factory: SMTPFactory | None = None,
) -> bool:
    new = sum(
        1 for lt, entries in lists.items() if lt != "combined" for e in entries if e.change == "new"
    )
    subject = f"[Top 10] {fmt_date(day, '%b %-d')}: " + ", ".join(
        f"#1 {LIST_LABELS[lt]}: {entries[0].name}"
        for lt, entries in lists.items()
        if lt != "combined" and entries
    )
    if new:
        subject += f" ({new} new)"
    return send_email(
        s,
        subject,
        summary_text(day, lists),
        summary_html(day, lists, s.site_url),
        smtp_factory=smtp_factory,
    )
