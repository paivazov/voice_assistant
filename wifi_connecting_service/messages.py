"""
User-facing Ukrainian strings for the Wi-Fi onboarding service.

Spoken prompts are played through the box's speaker; UI strings are rendered in
the captive-portal page.  Kept in one place so wording can be reviewed and
translated easily.
"""

from __future__ import annotations


def offline_prompt(hotspot_ssid_spoken: str) -> str:
    """Spoken when the box is offline and the hotspot has just come up.

    Played with offline Piper TTS — there is no internet at this point.

    Takes the *spoken* rendering of the SSID, not the SSID itself.  The
    Ukrainian voice is character-level and its alphabet is lowercase Cyrillic
    plus punctuation, so a literal "VoiceBox-Setup" — and the "wi-fi" that used
    to be in this very string — is dropped from the audio entirely.  Everything
    spoken here must be Cyrillic; see ``WifiSettings.hotspot_ssid_spoken``.

    The password is deliberately not read out — the same phoneme gap makes it
    unintelligible, so the prompt points at the manual instead.
    """
    return (
        "Для роботи колонки під'єднайте, будь ласка, до вай-фай. "
        f"Для підключення під'єднайтесь до мережі {hotspot_ssid_spoken}, "
        "пароль вказано в інструкції, "
        "та введіть дані для входу."
    )


# Spoken after a verified connection, just before tearing down the hotspot.
SUCCESS_SPOKEN = "Успішно під'єднано"

# Shown in the page below the password field on an authentication failure.
BAD_PASSWORD_UI = "Невірний пароль. Спробуйте ще раз."

# Shown for non-authentication connection failures.
CONNECT_FAILED_UI = "Не вдалося під'єднатися. Спробуйте ще раз."
