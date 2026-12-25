"""Status and decision labels."""

# Status of an approval.
PAST, NO_END, UNKNOWN = "Past its end date", "No end date", "Could not check"
IN_TIME, ENDED, FOR_GOOD = "Still in time", "Ended", "Made permanent"
NEEDS_DECISION = (PAST, NO_END, UNKNOWN)

# Choices for a decision. The last one is only offered if no system can tell.
END, EXTEND, KEEP, OVER = "End it", "Extend it", "Make it permanent", "It has already ended"

# State of a decision.
DONE, ON_HOLD = "done", "on hold"


def many(number, thing):
    """Format a count, e.g. "1 message" or "2 messages"."""
    return f"{number:,} {thing}{'s' * (number != 1)}"
