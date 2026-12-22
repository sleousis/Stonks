"""Every word the sample tour shows, in English and Greek. The Greek
follows the console's catalogue (``web/src/app/core/i18n/el.json``) and
``docs/design/vocabulary.md``."""

from __future__ import annotations

from typing import Literal

Lang = Literal["en", "el"]

WORDS: dict[Lang, dict[str, str]] = {
    "en": {
        "sample": "Sample data",
        "paper": "Paper",
        "read_only": "Read only",
        "banner": (
            "Every figure, name and trade here is made up. "
            "These pages are plain files: they never contact a Stonks install, and nothing on them "
            "can be changed or sent."
        ),
        "nav_label": "Tour pages",
        "skip": "Skip to the page",
        "lang_switch": "Ελληνικά",
        "page_index": "Today",
        "page_portfolio": "Portfolio",
        "page_strategies": "Strategies",
        "page_lab": "Lab",
        "index_title": "Today",
        "index_lead": (
            "What Stonks did on one trading day for a sample portfolio: the prices it read, "
            "the signals it worked out, the checks it ran and the trades that filled."
        ),
        "value": "Value",
        "day_change": "Today",
        "total_return": "Since the start",
        "cash": "Cash",
        "tape_title": "The day, in order",
        "col_time": "Time",
        "col_event": "What happened",
        "col_ticker": "Ticker",
        "col_quantity": "Quantity",
        "col_price": "Price",
        "tape_prices": "Read the closing prices",
        "tape_signals": "Worked out the signals of each strategy it follows",
        "tape_checks": "Checked every order against the risk limits",
        "tape_filled": "Filled on paper",
        "tape_skipped": "Skipped: the trade was too small to be worth its cost",
        "tape_summary": "Sent the daily summary",
        "buy": "Buy",
        "sell": "Sell",
        "portfolio_title": "Sample portfolio",
        "portfolio_lead": (
            "A paper portfolio with pretend money, filled inside Stonks. "
            "It holds five made-up companies."
        ),
        "curve_title": "Value over the year",
        "curve_label": "Value over the year, from {start} to {end}",
        "holdings_title": "Holdings",
        "col_name": "Name",
        "col_sector": "Sector",
        "col_value": "Value",
        "col_weight": "Weight",
        "col_pnl": "Profit or loss",
        "strategies_title": "Strategies",
        "strategies_lead": (
            "A strategy climbs a ladder before anyone can follow it: it is tested in the lab, "
            "then trades a test book on trial, then is approved. Many never make it, and they "
            "stay on the list."
        ),
        "col_strategy": "Strategy",
        "col_status": "Status",
        "col_sharpe": "Return for its risk",
        "col_drop": "Worst drop",
        "col_days": "Days on trial",
        "status_shadow": "On trial",
        "status_active": "Approved",
        "status_retired": "Retired",
        "strat_momentum": "Sample momentum",
        "strat_momentum_about": "Holds the shares that rose most over the past year.",
        "strat_quality": "Sample quality tilt",
        "strat_quality_about": "Leans toward companies with steady profits and little debt.",
        "strat_dip": "Sample buy the dip",
        "strat_dip_about": "Bought shares after sharp falls. It stopped earning and was retired.",
        "lab_title": "A lab result",
        "lab_lead": (
            "Before a strategy can be approved, the lab tries it on years of past prices and "
            "runs tests that look for luck, overfitting and hidden costs."
        ),
        "lab_period": "Tested from {start} to {end}, {trials} settings tried",
        "col_check": "Test",
        "col_result": "Result",
        "col_figure": "Figure",
        "check_costs": "Still earns after trading costs (return for its risk)",
        "check_lockbox": "Holds up on years kept aside until the end (return for its risk)",
        "check_luck": "Chance the result is not luck, after all the settings tried",
        "check_overfit": "Chance it was fitted to the past (lower is better)",
        "check_regimes": "Earns in rising, falling and flat markets (periods that earned)",
        "passed": "Passed",
        "failed": "Failed",
        "verdict_title": "Verdict",
        "verdict": (
            "Not yet. It failed one test, so it stays on trial and cannot be approved. "
            "Stonks keeps the failure on record."
        ),
        "footer": (
            "Made-up figures for a tour of Stonks. Past results, real or made up, "
            "do not predict future ones."
        ),
        "as_of": "Sample day {day}",
    },
    "el": {
        "sample": "Δείγμα δεδομένων",
        "paper": "Εικονικά",
        "read_only": "Μόνο ανάγνωση",
        "banner": (
            "Κάθε αριθμός, όνομα και συναλλαγή εδώ είναι φανταστικά. "
            "Οι σελίδες είναι απλά αρχεία: δεν επικοινωνούν ποτέ με εγκατάσταση του Stonks "
            "και τίποτα σε αυτές δεν αλλάζει ούτε αποστέλλεται."
        ),
        "nav_label": "Σελίδες της περιήγησης",
        "skip": "Μετάβαση στη σελίδα",
        "lang_switch": "English",
        "page_index": "Σήμερα",
        "page_portfolio": "Χαρτοφυλάκιο",
        "page_strategies": "Στρατηγικές",
        "page_lab": "Εργαστήριο",
        "index_title": "Σήμερα",
        "index_lead": (
            "Τι έκανε το Stonks σε μία ημέρα συναλλαγών για ένα δείγμα χαρτοφυλακίου: "
            "τις τιμές που διάβασε, τα σήματα που υπολόγισε, τους ελέγχους που έτρεξε "
            "και τις συναλλαγές που εκτελέστηκαν."
        ),
        "value": "Αξία",
        "day_change": "Σήμερα",
        "total_return": "Από την αρχή",
        "cash": "Μετρητά",
        "tape_title": "Η ημέρα, με τη σειρά",
        "col_time": "Ώρα",
        "col_event": "Τι έγινε",
        "col_ticker": "Σύμβολο",
        "col_quantity": "Ποσότητα",
        "col_price": "Τιμή",
        "tape_prices": "Διάβασε τις τιμές κλεισίματος",
        "tape_signals": "Υπολόγισε τα σήματα κάθε στρατηγικής που ακολουθεί",
        "tape_checks": "Έλεγξε κάθε εντολή με τα όρια κινδύνου",
        "tape_filled": "Εκτελέστηκε εικονικά",
        "tape_skipped": "Παραλείφθηκε: η συναλλαγή ήταν πολύ μικρή για να αξίζει το κόστος της",
        "tape_summary": "Έστειλε την ημερήσια σύνοψη",
        "buy": "Αγορά",
        "sell": "Πώληση",
        "portfolio_title": "Δείγμα χαρτοφυλακίου",
        "portfolio_lead": (
            "Ένα εικονικό χαρτοφυλάκιο με φανταστικά χρήματα, που εκτελείται μέσα στο Stonks. "
            "Έχει πέντε φανταστικές εταιρείες."
        ),
        "curve_title": "Αξία μέσα στο έτος",
        "curve_label": "Αξία μέσα στο έτος, από {start} έως {end}",
        "holdings_title": "Θέσεις",
        "col_name": "Όνομα",
        "col_sector": "Κλάδος",
        "col_value": "Αξία",
        "col_weight": "Βάρος",
        "col_pnl": "Κέρδος ή ζημία",
        "strategies_title": "Στρατηγικές",
        "strategies_lead": (
            "Μια στρατηγική ανεβαίνει μια σκάλα πριν μπορέσει κάποιος να την ακολουθήσει: "
            "δοκιμάζεται στο εργαστήριο, μετά συναλλάσσεται σε δοκιμαστικό βιβλίο σε δοκιμή "
            "και μετά εγκρίνεται. Πολλές δεν τα καταφέρνουν και μένουν στη λίστα."
        ),
        "col_strategy": "Στρατηγική",
        "col_status": "Κατάσταση",
        "col_sharpe": "Απόδοση για τον κίνδυνό της",
        "col_drop": "Χειρότερη πτώση",
        "col_days": "Ημέρες σε δοκιμή",
        "status_shadow": "Σε δοκιμή",
        "status_active": "Εγκεκριμένη",
        "status_retired": "Αποσυρμένη",
        "strat_momentum": "Δείγμα ορμής",
        "strat_momentum_about": "Κρατά τις μετοχές που ανέβηκαν περισσότερο τον τελευταίο χρόνο.",
        "strat_quality": "Δείγμα ποιότητας",
        "strat_quality_about": "Προτιμά εταιρείες με σταθερά κέρδη και λίγο χρέος.",
        "strat_dip": "Δείγμα αγοράς στην πτώση",
        "strat_dip_about": (
            "Αγόραζε μετοχές μετά από απότομες πτώσεις. Έπαψε να κερδίζει και αποσύρθηκε."
        ),
        "lab_title": "Ένα αποτέλεσμα εργαστηρίου",
        "lab_lead": (
            "Πριν εγκριθεί μια στρατηγική, το εργαστήριο τη δοκιμάζει σε χρόνια παλιών "
            "τιμών και τρέχει ελέγχους για τύχη, υπερπροσαρμογή και κρυφό κόστος."
        ),
        "lab_period": "Δοκιμή από {start} έως {end}, {trials} ρυθμίσεις δοκιμάστηκαν",
        "col_check": "Έλεγχος",
        "col_result": "Αποτέλεσμα",
        "col_figure": "Αριθμός",
        "check_costs": "Κερδίζει και μετά το κόστος συναλλαγών (απόδοση για τον κίνδυνό της)",
        "check_lockbox": (
            "Αντέχει σε χρόνια που φυλάχτηκαν ως το τέλος (απόδοση για τον κίνδυνό της)"
        ),
        "check_luck": "Πιθανότητα το αποτέλεσμα να μην είναι τύχη, μετά από όλες τις ρυθμίσεις",
        "check_overfit": "Πιθανότητα να ταιριάχτηκε στο παρελθόν (όσο μικρότερη τόσο καλύτερα)",
        "check_regimes": (
            "Κερδίζει σε ανοδικές, πτωτικές και σταθερές αγορές (περίοδοι με κέρδος)"
        ),
        "passed": "Πέρασε",
        "failed": "Απέτυχε",
        "verdict_title": "Ετυμηγορία",
        "verdict": (
            "Όχι ακόμη. Απέτυχε σε έναν έλεγχο, άρα μένει σε δοκιμή και δεν μπορεί να εγκριθεί. "
            "Το Stonks κρατά την αποτυχία καταγεγραμμένη."
        ),
        "footer": (
            "Φανταστικοί αριθμοί για μια περιήγηση στο Stonks. Τα αποτελέσματα του παρελθόντος, "
            "πραγματικά ή φανταστικά, δεν προβλέπουν τα μελλοντικά."
        ),
        "as_of": "Ημέρα δείγματος {day}",
    },
}


def word(lang: Lang, key: str, **values: object) -> str:
    """The text for ``key`` in ``lang``, with ``{name}`` filled in."""
    text = WORDS[lang][key]
    return text.format(**values) if values else text
