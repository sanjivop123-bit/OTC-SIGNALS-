'''OTC SIGNAL bot entrypoint. Start: python run.py'''
import logging
import os
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from otcbot import config

logging.basicConfig(level=config.LOG_LEVEL, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
for _n in ('httpx', 'httpcore', 'telegram', 'websockets'):
    logging.getLogger(_n).setLevel(logging.WARNING)  # httpx INFO logs would print the bot token in URLs
log = logging.getLogger('run')
APP = None


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'OTC SIGNAL running'
        if self.path.startswith('/health') and APP is not None:
            import json
            f = APP.feed
            body = json.dumps({'ok': True, 'quotex_connected': f.connected, 'otc_open': len(f.tradable()),
                               'engine_on': bool(APP.engine and APP.engine.on)}).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.send_response(200); self.end_headers()

    def log_message(self, *a):
        pass


def keepalive(url):
    while True:
        time.sleep(600)
        try:
            urllib.request.urlopen(url + '/health', timeout=15).read()
        except Exception:
            pass


def main():
    global APP
    srv = HTTPServer(('0.0.0.0', int(os.getenv('PORT', '10000'))), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if os.getenv('RENDER_EXTERNAL_URL'):
        threading.Thread(target=keepalive, args=(os.environ['RENDER_EXTERNAL_URL'],), daemon=True).start()
    if not config.TOKEN:
        raise SystemExit('TELEGRAM_BOT_TOKEN is not set')
    from otcbot.telegram_app import App
    try:   # entry lead time + separate trend stream + /result (original engine logic is not rewritten)
        from otcbot import result_view, trend_results, trend_tuning
        trend_tuning.apply()
        result_view.apply()
        trend_results.install()
    except Exception as ex:  # noqa
        log.warning('trend stream not installed: %s', ex)
    try:   # live tick -> 1M candles: scans read candles from memory instead of slow, gappy broker history
        from otcbot import tickfeed
        tickfeed.apply()   # keep AFTER trend_tuning: it wraps the feed that trend_tuning patched
    except Exception as ex:  # noqa
        log.warning('tickfeed not installed: %s', ex)
    try:   # stronger trend signals: must also agree with the 5-minute trend
        from otcbot import strong
        strong.apply()
    except Exception as ex:  # noqa
        log.warning('5M filter not installed: %s', ex)
    try:   # /assets diagnostic
        from otcbot import diag
        diag.apply()
    except Exception as ex:  # noqa
        log.warning('diag not installed: %s', ex)
    try:   # self-check: reconnect a stuck feed and tell the admin
        from otcbot import watchdog
        watchdog.apply()
    except Exception as ex:  # noqa
        log.warning('watchdog not installed: %s', ex)
    APP = App()
    APP.build().run_polling(drop_pending_updates=True)


if __name__ == '__main__':
    main()
