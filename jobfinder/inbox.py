"""Preview optional inbox sources or save selected research leads and interviews."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from . import config, leads, mail_import, tracker
from . import inbox_calendar as calendar
from . import inbox_sources as sources
from .inbox_calendar import InboxProblem


def _limits(low, high):
    def parse(value):
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"choose a number between {low} and {high}")
        return number

    return parse


def _actions(parser, *, interviews=False, leads=True):
    actions = parser.add_mutually_exclusive_group()
    if leads:
        actions.add_argument("--save", action="store_true", help="save deduplicated research leads locally")
        parser.add_argument("--db", type=Path, default=config.DB_PATH, help="local SQLite path")
    if interviews:
        actions.add_argument("--export", type=Path, metavar="FILE.ics", help="create a local calendar file")
        actions.add_argument("--calendar", action="store_true", help="import into the authorized primary calendar")
        parser.add_argument("--select", help="interview fingerprint shown by a previous preview")


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="source", required=True)
    gmail = sub.add_parser("gmail", help="read a custom Gmail label")
    gmail.add_argument("--label", required=True, help="exact name of a custom label")
    gmail.add_argument("--limit", type=_limits(1, 20), default=10)
    _actions(gmail, interviews=True)

    interview = sub.add_parser("interview", help="read confirmed interviews from a local email or calendar file")
    interview.add_argument("file", type=Path, metavar="FILE")
    _actions(interview, interviews=True, leads=False)

    x = sub.add_parser("x", help="read a single page of X recent search results")
    x.add_argument("--query", required=True)
    x.add_argument("--limit", type=_limits(10, 100), default=10)
    _actions(x)

    instagram = sub.add_parser("instagram", help="read recent public posts with an approved hashtag API")
    instagram.add_argument("--hashtag", required=True)
    instagram.add_argument("--limit", type=_limits(1, 50), default=10)
    _actions(instagram)

    telegram = sub.add_parser("telegram", help="read links from your private chat with a dedicated bot")
    telegram.add_argument("--limit", type=_limits(1, 100), default=100)
    _actions(telegram)

    pasted = sub.add_parser("links", help="read pasted public posting and social links")
    pasted.add_argument("links", nargs="+", metavar="URL_OR_TEXT")
    _actions(pasted)
    return parser


def _read_interviews(path):
    suffix = path.suffix.lower()
    if suffix not in {".eml", ".ics"} or not path.is_file():
        raise InboxProblem("Choose a regular local .eml or .ics file.")
    if suffix == ".ics":
        with path.open("rb") as file:
            raw = file.read(calendar.MAX_CALENDAR_BYTES + 1)
        if len(raw) > calendar.MAX_CALENDAR_BYTES:
            raise InboxProblem("Calendar file exceeds the 100 KB limit.")
        return calendar.parse_calendar(raw)
    with path.open("rb") as file:
        raw = file.read(mail_import.MAX_BYTES + 1)
    mail_import.inspect_message(raw)
    return calendar.from_message(raw)


def _present_interviews(args, notices, http):
    interviews = calendar.resolve(notices)
    if args.export or args.calendar:
        item = calendar.select(interviews, args.select)
        if args.export:
            calendar.export(item, args.export)
            print("Created a private interview calendar file.")
        else:
            token = sources.google_access_token(http, "JOBFINDER_CALENDAR_OAUTH_FILE", calendar.CALENDAR_SCOPE)
            created = calendar.import_primary(http, item, token)
            print("Imported a private interview." if created else "This interview is already on the calendar.")
        return
    print(f"Confirmed interview time ranges: {len(interviews)}.")
    for item in interviews:
        print(f"  {item.selection}  {item.start.isoformat()} to {item.end.isoformat()} (UTC)")


def _gmail(args, http):
    token = sources.google_access_token(http, "JOBFINDER_GMAIL_OAUTH_FILE", sources.GMAIL_SCOPE)
    raw_messages, more = sources.gmail_messages(http, args.label, args.limit, token)
    parsed = [mail_import.inspect_message(raw) for raw in raw_messages]
    if more:
        print("More messages are on this label. This run processed the first page.")
    if args.save:
        with tracker.session(write=True, db_path=args.db) as conn:
            count = sum(mail_import.save(conn, item)["signals_added"] for item in parsed)
        print(f"Saved {count} new research leads from {len(parsed)} labeled messages.")
        return
    interviews = [item for raw in raw_messages for item in calendar.from_message(raw)]
    if not args.export and not args.calendar:
        links = dict.fromkeys(link for item in parsed for link in item.links)
        print(f"Labeled messages: {len(parsed)}. Direct posting links: {len(links)}.")
        for provider, url in links:
            print(f"  {provider}  {url}")
    _present_interviews(args, interviews, http)


def _social(args, http):
    if args.source == "x":
        signals = sources.x_signals(http, args.query, args.limit)
        source = "X recent search"
    elif args.source == "instagram":
        signals = sources.instagram_signals(http, args.hashtag, args.limit)
        source = "Instagram hashtag search"
    elif args.source == "telegram":
        signals = sources.telegram_signals(http, args.limit)
        source = "Owner-forwarded Telegram message"
    else:
        signals = sources.collect(url for text in args.links for url in sources.text_links(text))
        source = "Owner-pasted link"
    if args.save:
        with tracker.session(write=True, db_path=args.db) as conn:
            added = sum(
                leads.add_signal(
                    conn, kind=signal.kind, title=f"{signal.platform} research lead",
                    url=signal.url, source=source,
                )
                for signal in signals
            )
        print(f"Saved {added} new research leads.")
    else:
        print(f"Research leads: {len(signals)}.")
        for signal in signals:
            print(f"  {signal.platform}  {signal.url}")


def main(argv=None, *, http=None):
    parser = _parser()
    args = parser.parse_args(argv)
    http = http or sources.request
    if args.source in {"gmail", "interview"} and bool(args.select) != bool(args.export or args.calendar):
        parser.error("--select is required with --export or --calendar")
    try:
        if args.source == "gmail":
            _gmail(args, http)
        elif args.source == "interview":
            _present_interviews(args, _read_interviews(args.file), http)
        else:
            _social(args, http)
    except (InboxProblem, mail_import.ImportProblem) as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, RecursionError, sqlite3.Error):
        print("Could not process the intake. Check the input and local file access.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
