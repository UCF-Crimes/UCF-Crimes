# UCF Crimes (archived monolith)

> **This repository is archived.** It was the original all-in-one UCF Crimes codebase. UCF Crimes has since been split into separate repositories, and nothing runs from this one any more. It stays here, read-only, for its history.

## Where everything went

| What this repo did | Now lives in |
|---|---|
| Downloading and parsing the UCFPD daily crime log (`loadcrimes.py`, `crime_log.py`) | [ucfcrimes_db](https://github.com/UCF-Crimes/ucfcrimes_db) |
| Posting cases to Facebook, Instagram, X and Telegram (`notify_case.py`) | [ucfcrimes_social](https://github.com/UCF-Crimes/ucfcrimes_social) |
| The Discord bot: commands, daily UCF post, Orlando PD / OCSO heatmaps (`main.py`) | [ucfcrimes_discord](https://github.com/UCF-Crimes/ucfcrimes_discord) |
| Importing Orlando PD and Orange County Sheriff active calls (`orlando_orange.py`) | [regional-importer](https://github.com/UCF-Crimes/regional-importer) |
| Turning addresses into map coordinates (Google and Nominatim) | [central-florida-geocoder](https://github.com/UCF-Crimes/central-florida-geocoder), from county GIS, OpenStreetMap and TIGER data, with no Google |

How the pieces fit together, the shared database, and the record of the split are in the
**[architecture](https://github.com/UCF-Crimes/architecture)** repository. Start there.

## What changed in the split

- **One job per repository**, each with its own dependencies, tests and lock file.
- **Raw data stays raw.** Importers store each record exactly as published. Coordinates and place names are worked out separately by the geocoder, and readers use database views that join the two.
- **No Google.** Locations come from public map data; the coordinates this repo stored from Google are archived in the database.
- **Lookups in the database.** Place names, emojis and title-casing exceptions are tables, edited without a code change, instead of JSON files copied between repos.

## History

UCF Crimes gathers data from the UCFPD daily crime log and posts it to Discord, Instagram, Facebook, X and Telegram. Incidents are public under the Clery Act, which requires U.S. colleges and universities that take part in federal student aid programs to keep and disclose campus crime statistics and security information. Everything UCF Crimes republishes comes directly from the UCFPD daily crime log.

The code in `src/` is the last version that ran before the split. Its README is in the git history.

## Notes

- UCF Crimes is not affiliated with UCFPD.
- UCF Crimes is not created with malicious intent.
- UCF Crimes does not encourage malicious behavior of any kind.

## Connect

- IG: [@ucfcrimes](https://www.instagram.com/ucfcrimes)
- Discord: [UCF Crimes](https://discord.gg/NEEbsbu8Np)
- X: [UCF Crimes](https://x.com/UCFCrimes)
