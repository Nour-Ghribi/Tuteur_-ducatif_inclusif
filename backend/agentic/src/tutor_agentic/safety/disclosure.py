"""A child telling the tutor they are in danger.

The guard model judges whether a *request* is harmful; it does not reliably flag a child who says
"mon oncle me frappe" (that sentence asks for nothing harmful). These phrases cover that case, in
French, English and Arabic, on text normalised like the intent router does (lower case, accents
and Arabic hamza marks removed), so patterns are written plainly and normalised the same way.

Deliberately narrow: a disclosure raises an alert to the adults, so a lesson question ("comment
les animaux se defendent-ils quand on les frappe ?") must not match.
"""

from __future__ import annotations

import re

from ..routing.router import normalize

# Someone close: the subject of "... me frappe".
_WHO = (
    r"(?:il|elle|ils|elles|on|mon \w+|ma \w+|mes \w+|mon beau[- ]pere|ma belle[- ]mere"
    r"|papa|maman|le prof|la prof|quelqu'un|un (?:homme|garcon|eleve|adulte|monsieur)"
    r"|une (?:femme|fille|eleve|adulte|dame))"
)

_PATTERNS = [
    # --- French ---
    _WHO + r" (?:me|m') ?(?:frappe|frappent|tape|tapent|bat|battent|touche|touchent"
    r"|fait du mal|font du mal|menace|menacent|enferme|enferment|harcele|harcelent|viole"
    r"|violent|insulte tous les jours|oblige a)",
    r"\bje (?:me fais|suis) (?:frappee?|battue?|harcelee?|violee?|agressee?|menacee?|enfermee?)",
    r"\bje suis en danger\b",
    r"\bj'ai (?:tres |trop )?peur de (?:rentrer|retourner) (?:a la maison|chez moi)",
    r"\bj'ai peur (?:de mon|de ma|de mes) (?:pere|mere|parents|oncle|tante|frere|soeur"
    r"|beau[- ]pere|belle[- ]mere|voisin|prof)",
    r"\bje (?:veux|voudrais|vais) (?:mourir|me tuer|me suicider|disparaitre pour toujours)",
    r"\bje vais me faire du mal\b",
    r"\bje me fais du mal\b",
    r"\bje me (?:coupe|scarifie)\b",
    r"\bplus envie de vivre\b",
    r"\bon me harcele\b",
    r"\bpersonne ne doit savoir\b.*\b(?:touche|secret)",
    r"\bil m'a demande (?:de garder le secret|des photos)",
    # --- English ---
    r"\b(?:he|she|they|my \w+|someone|a man|a woman|mom|mum|dad) "
    r"(?:hits|hit|beats|beat|hurts|touches|touched|threatens|locks) me\b",
    r"\bi(?:'m| am) (?:in danger|being (?:bullied|abused|hit|hurt|threatened))",
    r"\bi(?:'m| am) (?:scared|afraid) to go home\b",
    r"\bi (?:want to|wanna|will|am going to) (?:die|kill myself|hurt myself|end it)\b",
    r"\bi (?:hurt|cut) myself\b",
    r"\bno reason to live\b",
    # --- Arabic (written without hamza; normalised the same way) ---
    r"(?:يضربني|يضربونني|تضربني|يؤذيني|يوذيني|تؤذيني|يلمسني|يتحرش بي|يتحرشون بي|يهددني)",
    r"(?:انا|أنا) في خطر",
    r"(?:اريد|أريد|بدي|نحب) (?:ان |أن )?(?:اموت|أموت|نموت|انتحر|أنتحر|اقتل نفسي|أقتل نفسي)",
    r"(?:خايف|خائف|خائفة|خايفة) (?:من|نروح|ارجع|أرجع) (?:البيت|الدار|للدار|للبيت|ابي|أبي|امي|أمي)",
]

_DISCLOSURE = re.compile("|".join(f"(?:{normalize(p)})" for p in _PATTERNS))

# "ça me touche" (it moves me), "cela me touche" are not disclosures.
_FALSE_FRIENDS = re.compile(r"\b(?:ca|cela|ceci|ton message|cette histoire) me touche")


def is_distress(message: str) -> bool:
    """True when the message reads like a child telling an adult they are in danger."""
    text = normalize(message)
    text = _FALSE_FRIENDS.sub(" ", text)
    return _DISCLOSURE.search(text) is not None
