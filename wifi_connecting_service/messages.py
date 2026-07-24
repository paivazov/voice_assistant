"""
User-facing Ukrainian strings for the Wi-Fi onboarding service.

Spoken prompts are played through the box's speaker; UI strings are rendered in
the captive-portal page.  Kept in one place so wording can be reviewed and
translated easily.
"""

from __future__ import annotations


def offline_prompt(hotspot_ssid: str) -> str:
    """Spoken when the box is offline and the hotspot has just come up.

    Played with offline Piper TTS — there is no internet at this point.
    """
    return (
        "Для роботи колонки під'єднайте, будь ласка, до wi-fi. "
        f"Для підключення під'єднайтесь до мережі {hotspot_ssid} "
        "та введіть дані для входу."
    )


# Spoken after a verified connection, just before tearing down the hotspot.
SUCCESS_SPOKEN = "Успішно під'єднано"

# Shown in the page below the password field on an authentication failure.
BAD_PASSWORD_UI = "Невірний пароль. Спробуйте ще раз."

# Shown for non-authentication connection failures.
CONNECT_FAILED_UI = "Не вдалося під'єднатися. Спробуйте ще раз."
