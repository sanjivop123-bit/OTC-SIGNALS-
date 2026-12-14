"""Self-check for the Quotex feed. Every WATCHDOG_SEC seconds:
- connected but no live tick for 3 minutes -> reconnect by itself
- tell the admins when the feed goes down and when it is back (once each, no spam)
A dead session token cannot be repaired here; the alert asks for /token."""
import asyncio
import logging
import os
import time

log = logging.getLogger('watchdog')
try:
    EVERY = max(60, int(os.getenv('WATCHDOG_SEC', '120')))
except ValueError:
    EVERY = 120


def check(feed, store, state, now):
    """One pass. Returns the message for the admins, or None."""
    if feed.connected:
        state.setdefault('up_since', now)
        newest = max(store.last.values(), default=0)
        stuck = bool(store.last) and now - state['up_since'] > 180 and now - newest > 180
        if not stuck:
            state['fails'] = 0
            if state.pop('down', False):
                return 'Quotex feed is back. Nothing to do.'
            return None
        log.warning('no live tick for 3 minutes - reconnecting')
        feed.set_ssid(feed.ssid)
        state.pop('up_since', None)
    else:
        state.pop('up_since', None)
        feed.kick.set()                      # wake the reconnect loop now instead of waiting for its backoff
    state['fails'] = state.get('fails', 0) + 1
    if state['fails'] >= 3 and not state.get('down'):
        state['down'] = True
        return 'Quotex feed is down and reconnecting did not help. %s\nIf the token expired, send /token NEW_TOKEN.' % (feed.last_error or '')
    return None


async def _loop(app):
    from .tickfeed import ST
    state = {}
    while True:
        await asyncio.sleep(EVERY)
        try:
            msg = check(app.feed, ST, state, time.time())
            if msg:
                for a in app_admins():
                    await app.tg.bot.send_message(a, '🛠 ' + msg)
        except asyncio.CancelledError:
            raise
        except Exception as ex:  # noqa
            log.warning('watchdog error: %s', type(ex).__name__)


def app_admins():
    from . import config
    return config.ADMINS


def apply():
    from .telegram_app import App
    original = App.post_init

    async def post_init(self, application):
        await original(self, application)
        application.create_task(_loop(self))

    App.post_init = post_init
