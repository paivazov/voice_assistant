"""
User-facing Ukrainian strings for the Wi-Fi onboarding service.

Spoken prompts are played through the box's speaker; UI strings are rendered in
the captive-portal page.  Kept in one place so wording can be reviewed and
translated easily.
"""

from __future__ import annotations


def offline_prompt(hotspot_ssid: str, hotspot_password: str) -> str:
    """Spoken when the box is offline and the hotspot has just come up.

    Played with offline Piper TTS — there is no internet at this point.  The
    hotspot password is spoken too: the speaker is the only channel left when
    the box is offline, so a user who does not know it cannot get in at all.
    """
    return (
        "Для роботи колонки під'єднайте, будь ласка, до wi-fi. "
        f"Для підключення під'єднайтесь до мережі {hotspot_ssid}, "
        f"пароль {_spell_out(hotspot_password)}, "
        "та введіть дані для входу."
    )


def _spell_out(password: str) -> str:
    """Space out a password so Piper reads it character by character.

    Without this, "voicebox123" is read as a word plus "сто двадцять три" —
    unusable for typing it back in.
    """
    return " ".join(password)


# Spoken after a verified connection, just before tearing down the hotspot.
SUCCESS_SPOKEN = "Успішно під'єднано"

# Shown in the page below the password field on an authentication failure.
BAD_PASSWORD_UI = "Невірний пароль. Спробуйте ще раз."

# Shown for non-authentication connection failures.
CONNECT_FAILED_UI = "Не вдалося під'єднатися. Спробуйте ще раз."
