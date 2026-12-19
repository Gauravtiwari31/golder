"""Only in the test build: a pretend Telegram account, unless the file `real` exists in the app's folder."""
import os

from fake_app import Account, session_for

if os.path.exists(os.path.join(os.environ["HOME"], "real")):
    raise ImportError("use the real Telegram")
account = Account()
account.store.mib_per_second = 2
session_class = session_for(account)
