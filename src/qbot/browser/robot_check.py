"""Tells a site's robot check ("Just a moment...") from the page the agent asked for.

Such a page holds no answer, and the site is saying it doesn't want automated visitors. qbot
never tries to pass one: the model is told what the page is and to look elsewhere
(`ROBOT_CHECK`), and click, fill and select on it are refused (`LEAVE_IT`).

Told by words these pages are known to use, in English and Hebrew, and only on a short page, so
an article about robot checks, or a site's own form with an "I'm not a robot" box on it, isn't
taken for one. A kind it doesn't know is read as any other page.
"""

from qbot.browser.driver import Page

# A robot check says little; a page with more text than this is read as the page itself.
MAX_CHARS = 2_000

# How the titles of robot checks begin, in lower case.
TITLES = (
    "just a moment",  # Cloudflare
    "attention required! | cloudflare",
    "vercel security checkpoint",
    "pardon our interruption",  # Imperva
    "ddos-guard",
    "robot check",  # Amazon
    "are you a robot",  # Bloomberg
    "bot verification",
    "human verification",
    "verify you are human",
    "verifying you are human",
    "checking your browser",
)

# What their text says, in lower case with straight apostrophes. Whole requests, never the
# "I'm not a robot" beside a box, which ordinary forms have too.
PHRASES = (
    "verify you are human",
    "verify you are a human",
    "verify that you are human",
    "verify that you are a human",
    "verifying you are human",
    "confirm you are human",
    "confirm you are a human",
    "verify that you are a real user",
    "confirm that you are a real user",  # Kayak
    "are you a person or a robot?",  # Skyscanner
    "make sure you're not a robot",
    "make sure you are not a robot",
    "verify you are not a robot",
    "verify that you're not a robot",
    "verify that you are not a robot",
    "confirm you're not a robot",
    "confirm you are not a robot",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "unusual traffic from your computer network",  # Google
    "לוודא שאינך רובוט",  # Israel Railways
    "לוודא שאתה לא רובוט",
    "לוודא שאתם לא רובוט",
    "לאמת שאינך רובוט",
    "לאמת שאתה אנושי",
    "ודא שאתה אנושי",
)

ROBOT_CHECK = (
    "This isn't the page you asked for: it is the site's robot check, which keeps automated "
    "visitors like qbot's Browser out. Don't try to pass it, and don't open this site again in "
    "this Task. Look for the answer elsewhere before you give up: another of your tools (a web "
    "search, say; find one with tool_search) or another site. If nothing else has it, tell the "
    "Owner that this site keeps automated visitors out, and give the link."
)
LEAVE_IT = (
    "The page is the site's robot check, and the Browser never tries to pass one. Use another of "
    "your tools, or open another site with open_page."
)


def _plain(words: str) -> str:
    return " ".join(words.replace("’", "'").split()).casefold()


def is_robot_check(page: Page, text: str) -> bool:
    """Whether `page`, whose whole text is `text`, is a robot check in place of the page."""
    if len(text) > MAX_CHARS:
        return False
    if _plain(page.title).startswith(TITLES):
        return True
    said = _plain(text)
    return any(phrase in said for phrase in PHRASES)
