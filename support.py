"""Help center (SUP-1): FAQ content and the rules for customer messages to staff.

FAQ entries live in the faq_entries table so staff can edit them from the portal. Answers can use
the placeholders below, which are filled in from the booking rules in rentals.py when the page is
shown, so the help page can never quote a different tax rate, rental limit or extra price than the
app actually charges.
"""
import re

import rentals

SUBJECT_MAX = 100
MESSAGE_MAX = 1000
TOPIC_MAX = 40
QUESTION_MAX = 200
ANSWER_MAX = 1000

PLACEHOLDER = re.compile(r"\{(max_days|tax|extras|branch)\}")

# Loaded into faq_entries by the demo data (db.seed). Order here is the order shown on the page.
DEFAULT_FAQ = [
    ("Booking", "How do I book a car?",
     "Go to Search, pick your pick-up and return dates, filter by type, price or seats, then open "
     "a car and press Reserve this car. Your booking ID appears on My Rentals right away."),
    ("Booking", "How long can I rent a car for?",
     "Up to {max_days} days per booking, counting from the pick-up date. This includes any extensions."),
    ("Booking", "What does the price include?",
     "The daily rate times the number of days, plus any extras you choose and {tax} tax. The full "
     "price is shown before you confirm. It only changes if you extend the rental, and you see the "
     "extra cost before you agree to it."),
    ("Booking", "What extras can I add?", "{extras}. Extras are charged for every day of the rental."),
    ("Booking", "Can two people book the same car?",
     "No. The car is held for you from the moment you confirm, and nobody else can book it for "
     "overlapping dates."),
    ("Changing a rental", "Can I keep the car longer?",
     "Yes. On My Rentals, open Extend rental on an upcoming or current booking and pick a new return "
     "date. You'll see the extra cost before you confirm, and the answer is instant."),
    ("Changing a rental", "Why was my extension denied?",
     "The car is already booked by another customer after you, the vehicle is due for maintenance, "
     "or the rental would go over {max_days} days in total. The message tells you the latest date "
     "you can extend to, if there is one."),
    ("Changing a rental", "How much does an extension cost?",
     "The same daily rate and extras as your original booking, plus {tax} tax, for each extra day."),
    ("Changing a rental", "Can I cancel a booking?",
     "Yes, as long as you haven't picked up the car. Send staff a message from the Contact staff form "
     "below and choose the booking. Staff will cancel it and reply to confirm."),
    ("Pick-up and return", "Where do I pick up the car?",
     "At our {branch} branch. Show your booking ID at the counter."),
    ("Pick-up and return", "How do I return the car?",
     "On My Rentals, press Return vehicle under Self-Service Returns and enter the odometer reading, "
     "fuel level and the car's condition. Staff then inspect the car. You can return a car early, "
     "but once it's returned the rental can't be extended."),
    ("Pick-up and return", "Can a car be returned the same day someone else picks it up?",
     "Yes. A rental ends on the morning of its return date, so the next customer can pick the car up "
     "later that day."),
    ("Pick-up and return", "What if the car already has damage?",
     "Known damage is listed on the car's details page before you book. You won't be charged for "
     "anything already on file."),
    ("Account and payment", "Where can I see my past rentals?",
     "My Rentals lists your upcoming trips first, then your rental history, newest first, with dates, "
     "length and total cost."),
    ("Account and payment", "How do I pay?",
     "No payment is taken in the app. Your total is shown on My Rentals and you pay at the {branch} "
     "counter when you pick up the car. The app never asks for or stores card details."),
    ("Account and payment", "How do I contact staff?",
     "Sign in and use the Contact staff form at the bottom of this page. Staff replies appear on this "
     "page under Your messages, and the Help tab shows a dot when there's a new reply."),
]


def rule_values():
    """Current values for the placeholders staff can use in FAQ answers."""
    return {
        "max_days": str(rentals.MAX_RENTAL_DAYS),
        "tax": f"{rentals.TAX_RATE * 100:.0f}%",
        "extras": ", ".join(f"{name} (${price:.0f}/day)" for name, price in rentals.EXTRAS.values()),
        "branch": rentals.BRANCH,
    }


def fill(text, values=None):
    """Replace {max_days}, {tax}, {extras} and {branch}; any other braces are left as typed."""
    values = values or rule_values()
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], text)


def seed_faq(db):
    db.executemany("INSERT INTO faq_entries (topic, question, answer, position) VALUES (?, ?, ?, ?)",
                   [(t, q, a, (i + 1) * 10) for i, (t, q, a) in enumerate(DEFAULT_FAQ)])


def faq_entries(db):
    """Raw FAQ rows (placeholders not filled), grouped by topic in display order:
    [(topic, [row, ...]), ...]. A topic is placed where its first question is."""
    groups = {}
    for row in db.execute("SELECT * FROM faq_entries ORDER BY position, id"):
        groups.setdefault(row["topic"], []).append(row)
    return list(groups.items())


def faq(db):
    """FAQ for the help page with the business rules filled in: [(topic, [(question, answer), ...]), ...]."""
    values = rule_values()
    return [(topic, [(r["question"], fill(r["answer"], values)) for r in rows])
            for topic, rows in faq_entries(db)]


def parse_faq(form):
    """Validate the staff add/edit FAQ form. Returns (topic, question, answer) or raises ValueError."""
    fields = []
    for name, label, limit in (("topic", "Topic", TOPIC_MAX), ("question", "Question", QUESTION_MAX),
                               ("answer", "Answer", ANSWER_MAX)):
        value = " ".join((form.get(name) or "").split()) if name != "answer" else (form.get(name) or "").strip()
        if not value:
            raise ValueError(f"{label} is required.")
        if len(value) > limit:
            raise ValueError(f"{label} must be at most {limit} characters.")
        fields.append(value)
    return tuple(fields)


def parse_message(form, booking_ids):
    """Validate the customer contact form. Returns (subject, body, reservation_id or None)."""
    subject = " ".join((form.get("subject") or "").split())
    body = (form.get("body") or "").strip()
    if not subject or not body:
        raise ValueError("Add a subject and a message.")
    if len(subject) > SUBJECT_MAX:
        raise ValueError(f"Subject must be at most {SUBJECT_MAX} characters.")
    if len(body) > MESSAGE_MAX:
        raise ValueError(f"Message must be at most {MESSAGE_MAX} characters.")
    booking = form.get("reservation_id") or None
    if booking is not None:
        try:
            booking = int(booking)
        except ValueError:
            booking = None
        if booking not in booking_ids:
            raise ValueError("Choose one of your own bookings, or leave the booking blank.")
    return subject, body, booking


def parse_reply(form):
    reply = (form.get("reply") or "").strip()
    if not reply:
        raise ValueError("Write a reply before sending.")
    if len(reply) > MESSAGE_MAX:
        raise ValueError(f"Reply must be at most {MESSAGE_MAX} characters.")
    return reply
