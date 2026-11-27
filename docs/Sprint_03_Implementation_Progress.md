# 4. Implementation Progress

## Sprint three: Rental Changes & Customer Support – Dylan Plut

In sprint three we moved from staff tools back to the customer side of the app. The goal was to finish one story that had been on hold and start a second one:

- **Rental Extension (RENT-1):** "As a customer, I want to request an extension on the rental so that I can use the vehicle for longer."
- **Help Center (SUP-1), first part:** "As a customer, I want a help and FAQ page so that I can get answers without contacting staff."

We kept the same tech stack (Python, Flask, SQLite and Jinja templates) so the new features fit into the existing code without new tools. These changes were completed in this sprint:

- **Rental extensions.** Each upcoming or current booking on My Rentals now has an *Extend rental* panel. The customer picks a new return date and sees the extra days and cost, including tax, before confirming. The request is approved or denied straight away. If it's approved, the booking's return date and total are updated. If it's denied, the customer is told why and, where possible, the latest date they *can* extend to. This matches the backlog confirmation: "User extends date or is denied for the current vehicle."
- **Extension rules.** An extension is denied if another customer has booked the same car for the extra days, if the car has been flagged for maintenance, or if the rental would go over the 30-day maximum. Every request, approved or denied, is saved in a new `extension_requests` table so staff can later see how often customers want more time.
- **Help center.** The greyed-out Help tab from sprint one is now a working page. It has 13 FAQ answers in four topics (Booking, Changing a rental, Pick-up and return, Account and payment), a search box that filters questions as you type, and a link from the sign-in page so people can get help before they log in.
- **Tests.** We added 11 unit tests, bringing the suite to 26. They cover approved and denied extensions, the date limits, other customers' bookings and the help page.

We made edits to the following files:

- **rentals.py** <-- Added `upcoming_rentals()`, `extension_limit()` and `check_extension()`, the rules that decide whether an extension is allowed and what it costs.
- **app.py** <-- Added the `POST /rentals/<id>/extend` route and the public `/help` route.
- **support.py** (new) <-- The FAQ content for the help center.
- **schema.sql / db.py** <-- New `extension_requests` table, schema version bumped to 3, and demo bookings for the demo customer so there's something to extend.
- **Customer pages** (`rentals.html`, `help.html`, `base_customer.html`, `login.html`) <-- The extension panel with a live price preview, an "Extended" badge on changed bookings, the Help page, and the now-active Help tab:

<p>
<img src="screenshots/r1_extend_form.png" width="190" alt="Extend rental panel with price preview">
<img src="screenshots/r2_extend_approved.png" width="190" alt="Extension approved">
<img src="screenshots/r3_extend_denied.png" width="190" alt="Extension denied">
</p>
<p>
<img src="screenshots/h1_help.png" width="190" alt="Help and FAQ page">
<img src="screenshots/h2_help_search.png" width="190" alt="FAQ filtered by search">
</p>

*Top: extension request with price preview, then approved, then denied because another customer booked the car. Bottom: the Help & FAQ page, then filtered by searching "extend".*

- **test_app.py** <-- Tests for extensions (`RentalExtensionTests`) and the help center (`HelpCenterTests`).

For example, this function in `rentals.py` works out the latest date a booking can be extended to. It stops at whichever comes first: the 30-day limit, or the day the next customer picks up the same car.

```python
def extension_limit(db, booking):
    limit = date.fromisoformat(booking["pickup_date"]) + timedelta(days=MAX_RENTAL_DAYS)
    next_pickup = db.execute(
        "SELECT MIN(pickup_date) FROM reservations"
        " WHERE vehicle_id = ? AND id != ? AND status = 'confirmed' AND pickup_date >= ?",
        [booking["vehicle_id"], booking["id"], booking["return_date"]]).fetchone()[0]
    if next_pickup:
        limit = min(limit, date.fromisoformat(next_pickup))
    return limit
```

### Integration Between New and Existing Modules

Both features reuse code from earlier sprints rather than repeating it:

- **Pricing.** An extension is priced with the same `quote()` function used when the car was first booked, applied only to the extra days. The extension charges the same daily rate, extras and tax as the original booking.
- **Availability.** The extension check follows the sprint one booking rule: a rental may end on the same morning the next one starts. The staff dashboard, the utilization report and rental history all read the booking's return date, so an approved extension shows up across the app with no extra changes.
- **Help center.** The FAQ answers are built from the constants in `rentals.py` (tax rate, maximum rental length, extra prices, branch). If staff change a rule, the help page updates with it, and a test checks that they match.

### Technical Challenges

- **Two customers wanting the same days.** If one customer extends while another customer books the same car for those days, both checks could pass before either change saved. We solved this the same way as in sprint one: the database is locked (`BEGIN IMMEDIATE`) between checking and saving, so only one of them can succeed.
- **The date picker can't be trusted.** The date picker stops customers choosing a date past the limit, but anyone can edit the page and send a different date. The server re-checks every request, and the denied screenshot above was taken by bypassing the picker on purpose.
- **Saving denied requests.** A denied request undoes the database transaction, which at first also erased our record of the request. We now record the denial after the undo, so denied requests are kept for staff.
- **Changing the database again.** The new table would have broken existing `rental.db` files. Because of the version check we added in sprint two, raising `user_version` to 3 was enough for everyone's database to rebuild automatically.
- **FAQ answers going out of date.** A hand-written FAQ can easily say "30 days" or "13% tax" after the real rule has changed. Building the answers from the booking rules solved this.

### Still in Development (planned for the final submission)

- **Help Center (rest of SUP-1):** a *Contact staff* form so customers can send a question from the app, a staff inbox for replies, and letting staff edit FAQ entries from the portal instead of in code.
- **Staff Reservations page:** listing bookings and extension requests (approved and denied) for staff. The data is already being saved in `extension_requests`.
- **Self-Service Vehicle Return (INV-2):** Matthew added the first version this sprint: customers submit odometer, fuel and condition from My Rentals, and staff inspect each return before the car goes back into the fleet. Once a car has been returned, it can no longer be extended. Still to do: photos at return and the extra security checks from the backlog.
- **Payment for extensions:** the extra cost is added to the booking total, but as with original bookings no payment is taken yet. This is planned to go through a third-party payment processor.
