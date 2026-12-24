"""HTTP access to one store: slow, budgeted, and it gives up when refused."""
import random
import time
import urllib.error
import urllib.request

USER_AGENT = "ShelfPrice/0.1"
MAX_RETRY_WAIT = 5  # seconds
MAX_CONSECUTIVE_FAILURES = 5


class Blocked(Exception):
    """The store is refusing us. No more requests to it in this run."""


class FetchError(Exception):
    pass


class PoliteClient:
    def __init__(self, delay, max_requests, opener=urllib.request.urlopen, sleep=time.sleep):
        self.delay = delay
        self.max_requests = max_requests
        self.requests_made = 0
        self._failures = 0
        self._last = None
        self._opener = opener
        self._sleep = sleep

    def get(self, url):
        """Return the page text, or None for a 404."""
        for attempt in (1, 2):
            self._wait()
            try:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with self._opener(request, timeout=40) as response:
                    text = response.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    self._failures = 0
                    return None
                if error.code == 429 and attempt == 1:
                    self._sleep(self._retry_after(error))
                    continue
                if error.code in (401, 403, 429):
                    raise Blocked(f"HTTP {error.code}") from error
                self._fail(f"HTTP {error.code}")
            except OSError as error:  # URLError, timeouts, TLS problems
                self._fail(str(error))
            else:
                if "window._cf_chl_opt" in text or "/errors/validateCaptcha" in text:
                    raise Blocked("bot check page")
                self._failures = 0
                return text

    def _wait(self):
        if self.requests_made >= self.max_requests:
            raise Blocked(f"request budget of {self.max_requests} used up")
        if self._last is not None:
            pause = self.delay * random.uniform(1.0, 1.3) - (time.monotonic() - self._last)
            if pause > 0:
                self._sleep(pause)
        self._last = time.monotonic()
        self.requests_made += 1

    def _fail(self, reason):
        self._failures += 1
        if self._failures >= MAX_CONSECUTIVE_FAILURES:
            raise Blocked(f"{self._failures} failures in a row, last: {reason}")
        raise FetchError(reason)

    @staticmethod
    def _retry_after(error):
        try:
            seconds = int(error.headers.get("Retry-After", ""))
        except (TypeError, ValueError):
            seconds = 60
        if seconds > MAX_RETRY_WAIT:
            raise Blocked(f"asked to wait {seconds}s")
        return seconds
