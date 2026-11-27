"""Help center content (SUP-1).

The FAQ answers are built from the same constants the booking rules use (rentals.py), so the
help page can never quote a different tax rate, rental limit or extra price than the app charges.
"""
import rentals


def faq():
    """FAQ entries grouped by topic: [(topic, [(question, answer), ...]), ...]."""
    extras = ", ".join(f"{name} (${price:.0f}/day)" for name, price in rentals.EXTRAS.values())
    tax = f"{rentals.TAX_RATE * 100:.0f}%"
    days = rentals.MAX_RENTAL_DAYS
    return [
        ("Booking", [
            ("How do I book a car?",
             "Go to Search, pick your pick-up and return dates, filter by type, price or seats, then open "
             "a car and press Reserve this car. Your booking ID appears on My Rentals right away."),
            ("How long can I rent a car for?",
             f"Up to {days} days per booking, counting from the pick-up date. This includes any extensions."),
            ("What does the price include?",
             f"The daily rate times the number of days, plus any extras you choose and {tax} tax. "
             "The total is shown before you confirm and nothing changes after you book."),
            ("What extras can I add?", f"{extras}. Extras are charged for every day of the rental."),
            ("Can two people book the same car?",
             "No. The car is held for you from the moment you confirm, and nobody else can book it "
             "for overlapping dates."),
        ]),
        ("Changing a rental", [
            ("Can I keep the car longer?",
             "Yes. On My Rentals, open Extend rental on an upcoming or current booking and pick a new "
             "return date. You'll see the extra cost before you confirm, and the answer is instant."),
            ("Why was my extension denied?",
             "The car is already booked by another customer after you, the vehicle is due for "
             f"maintenance, or the rental would go over {days} days in total. The message tells you "
             "the latest date you can extend to, if there is one."),
            ("How much does an extension cost?",
             f"The same daily rate and extras as your original booking, plus {tax} tax, for each extra day."),
        ]),
        ("Pick-up and return", [
            ("Where do I pick up the car?",
             f"At our {rentals.BRANCH} branch. Show your booking ID at the counter."),
            ("Can a car be returned the same day someone else picks it up?",
             "Yes. A rental ends on the morning of its return date, so the next customer can pick the car "
             "up later that day."),
            ("What if the car already has damage?",
             "Known damage is listed on the car's details page before you book. You won't be charged "
             "for anything already on file."),
        ]),
        ("Account and payment", [
            ("Where can I see my past rentals?",
             "My Rentals lists your upcoming trips first, then your rental history, newest first, with "
             "dates, length and total cost."),
            ("Do you store my card details?",
             "No. Payment is handled by a secure payment processor and card details never reach our system."),
        ]),
    ]
