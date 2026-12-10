# UCF Crimes

UCF Crimes gathers data from the UCFPD daily crime log and posts information to Instagram, Discord, and X (Twitter). The UCF Crimes Discord has ability to query over dates, locations, report titles or status. Incidents are made public according to the Clery Act, a federal law that requires all U.S. colleges and universities (including foreign campuses of U.S. institutions), both public and private, participating in federal student aid programs to maintain and disclose certain crime statistics and campus security/fire information. All information republished by UCF Crimes is gathered directly from the UCFPD daily crime log, and no erronous or false information is injected into the posts.

## Running it

Code lives in `src/`. Run everything from the repo root, where `config.ini` (copy `config_template.ini`), `logs/` and `backups/` live:

```
uv sync                         # install the locked dependencies into .venv
uv run src/main.py              # Discord bot
uv run src/orlando_orange.py    # Orlando PD / OCSO refresher
uv run src/loadcrimes.py        # nightly: load the UCFPD daily crime log
uv run src/notify_case.py       # nightly: post yesterday's cases to Facebook/Instagram/Telegram
```

If `loadcrimes.py` can't read the crime log (e.g. UCFPD changes the PDF's table header), `uv run src/loadcrimes_legacy.py` loads it with the original token-based parser instead. That parser has known faults (it splits `INACTIVE` into campus `... IN` / disposition `ACTIVE`, and drops campuses other than Main, UCF and Rosen), so use it only until `src/crime_log.py` is fixed.

Dependencies are declared in `pyproject.toml` and pinned in `uv.lock` ([uv](https://docs.astral.sh/uv/)). `uv add <package>` adds one; Dependabot keeps the lock updated.

Logging: every script logs to stderr through `src/logging_setup.py`, at INFO by default; set `LOG_LEVEL=DEBUG` for raw feed rows and captions. Run by hand, lines are timestamped. Under systemd, each line carries its syslog priority, so `journalctl -u <unit> -p warning` shows only problems. `notify_case.py` exits with status 1 when any case failed to post anywhere.

Tests: `uv run pytest`. On a server, `uv sync --frozen --no-dev` installs without the test tools.

## Notes

- UCF Crimes is not affiliated with UCFPD
- UCF Crimes is not created with malicioius intent
- UCF Crimes does not encourage malicious behavior of any kind

## Connect

- IG: [@ucfcrimes](https://www.instagram.com/ucfcrimes)
- Discord: [UCF Crimes](https://discord.gg/NEEbsbu8Np)
- X: [UCF Crimes](https://x.com/UCFCrimes)