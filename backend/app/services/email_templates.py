"""Vietnamese account emails, as plain text with a matching simple HTML part."""

from __future__ import annotations

from html import escape

from app.services.mailer import OutgoingEmail

_BRAND = "Fashion Stylist"


def _html(title: str, intro: str, link: str, button: str, note: str) -> str:
    return f"""<!doctype html>
<html lang="vi"><body style="margin:0;background:#F7F4EF;font-family:Arial,Helvetica,sans-serif;color:#1C1916">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" style="max-width:520px;background:#FFFFFF;border:1px solid #E5DED3;border-radius:16px">
<tr><td style="padding:32px">
<p style="margin:0 0 24px;font-size:18px;font-weight:bold">{_BRAND}</p>
<h1 style="margin:0 0 12px;font-size:22px">{escape(title)}</h1>
<p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#4A433B">{escape(intro)}</p>
<p style="margin:0 0 24px"><a href="{escape(link, quote=True)}" style="display:inline-block;background:#1C1916;color:#F7F4EF;text-decoration:none;padding:12px 20px;border-radius:999px;font-weight:bold;font-size:15px">{escape(button)}</a></p>
<p style="margin:0 0 8px;font-size:13px;line-height:1.6;color:#6E655B">{escape(note)}</p>
<p style="margin:0;font-size:12px;line-height:1.6;color:#6E655B;word-break:break-all">{escape(link)}</p>
</td></tr></table></td></tr></table></body></html>"""


def verification_email(to: str, link: str, hours: int) -> OutgoingEmail:
    intro = "Bấm nút bên dưới để xác nhận email và bắt đầu dùng tài khoản của bạn."
    note = f"Liên kết có hiệu lực trong {hours} giờ và chỉ dùng được một lần. Nếu bạn không tạo tài khoản, hãy bỏ qua email này."
    return OutgoingEmail(
        to=to,
        subject=f"Xác nhận email cho tài khoản {_BRAND}",
        text=f"{intro}\n\n{link}\n\n{note}\n",
        html=_html("Xác nhận email của bạn", intro, link, "Xác nhận email", note),
    )


def password_reset_email(to: str, link: str, minutes: int) -> OutgoingEmail:
    intro = "Bạn vừa yêu cầu đặt lại mật khẩu. Bấm nút bên dưới để chọn mật khẩu mới."
    note = (
        f"Liên kết có hiệu lực trong {minutes} phút và chỉ dùng được một lần. "
        "Nếu bạn không yêu cầu, hãy bỏ qua email này; mật khẩu của bạn không thay đổi."
    )
    return OutgoingEmail(
        to=to,
        subject=f"Đặt lại mật khẩu {_BRAND}",
        text=f"{intro}\n\n{link}\n\n{note}\n",
        html=_html("Đặt lại mật khẩu", intro, link, "Đặt mật khẩu mới", note),
    )
