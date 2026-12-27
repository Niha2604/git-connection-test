# WinterRoute

WinterRoute matches winter road notices between Manali and Keylong (through the Atal Tunnel) to a traveller's **road segment, travel date and vehicle type**. It shows what each source says, how old it is, and where sources disagree.

> **Not live and not official.** Notices are typed in by hand from public sources. A missing restriction does not mean a road is open or safe. Always confirm with the police before travelling. WinterRoute is a student project and is not connected to the police, the Border Roads Organisation or any government body.

**Status: runs locally with AWS SAM CLI. It is not deployed to AWS.**

## Why

In December 2026, vehicle rules on this road changed several times in two weeks. On 16 December, the [district road status page](https://hplahaulspiti.nic.in/road-status/) listed Manali to Keylong as "Open" and showed 14 May 2024 as its last update. The [same district's daily report](https://cdn.s3waas.gov.in/s37647966b7343c29048673252e490f736/uploads/2026/12/17973984093554.pdf) listed Koksar to Darcha as open for 4x4 vehicles.

We held two preliminary interviews, with a homestay operator and a taxi operator. They described winter disruption. They do **not** show that travellers need this tool, so user need is not validated.

## How it works

```
Browser: public/ (HTML, CSS, JavaScript)
   |   GET /api/check?segment=...&date=...&vehicle=...
   v
API Gateway emulated by SAM CLI  ->  Python 3.13 Lambda function in Docker (src/)
   v
src/notices.db (SQLite, read-only)  <-  scripts/build_db.py  <-  data/notices.json
```

| Result | Meaning |
|---|---|
| Restriction found | A dated notice restricts this vehicle on this date |
| Sources disagree | Dated sources say different things |
| Uncertain | No notice covers this date, a restriction has no stated end, or there is no clear dated answer |
| No restriction recorded | A dated source covers this date and vehicle, and nothing entered here restricts it. This is **not** "open" |

- Expired notices stay visible but do not affect the result.
- The newest notice never wins automatically. A notice is replaced only when its source says so.
- A source with no stated validity is shown as disagreeing, but cannot cancel a dated restriction.
- A newer report or order that does not mention a vehicle cannot hide an earlier restriction on it. The result is "Uncertain" and the earlier restriction is shown.

## Technology

Python 3.13 Lambda function (run locally), AWS SAM CLI, SQLite, plain HTML, CSS and JavaScript, Python `unittest`. There are no third-party Python or JavaScript packages.

## Folders

```
data/notices.json         notices the app uses, each checked by a person
data/drafts.json          drafts waiting for a person to check; the app never reads this
db/schema.sql             database tables and rules
events/check.json         sample request for sam local invoke
public/                   the web page
scripts/build_db.py       validates notices and builds the database
scripts/review_drafts.py  checks drafts against their sources, one by one
src/app.py                Lambda handler
src/matching.py           matching, expiry and conflict rules
src/repository.py         reads the database
tests/                    automated tests, using fake data only
template.yaml             AWS SAM template
```

## Install and run (Windows)

You need Python 3.13 or newer, Docker Desktop (running) and AWS SAM CLI. In PowerShell, from the project folder:

```powershell
python scripts/build_db.py
sam build --use-container
sam local start-api --port 3000 --warm-containers EAGER --static-dir "$PWD\public"
```

Open <http://127.0.0.1:3000/index.html>. Press Ctrl+C to stop.

- The address needs `/index.html`, because SAM does not serve a page at `/`.
- `--static-dir` needs the full path. After a build, SAM would otherwise look inside `.aws-sam`.

Run the function once, without the page:

```powershell
sam local invoke WinterRouteFunction -e events/check.json
```

After changing `data/notices.json` or anything in `src/`, stop the app and run all three commands again.

## Tests

```powershell
python -m unittest discover -s tests
```

Test notices are fictional, labelled FAKE or TEST, and dated 2030. The build refuses to put them in the app database.

## Add a notice

1. Add it to `data/drafts.json`, copying the layout of an existing draft. Leave `last_checked_at` as `null`. Use `null` for anything the source does not say.
2. Run `python scripts/review_drafts.py`. It opens the source. Compare every field, then type `yes`.
3. Rebuild and restart the app.

Skip the draft `ls-road-status-page`. That page was last updated in May 2024, so it is not evidence of current road conditions. It is kept only as an example of an outdated source.

| `kind` | Use for |
|---|---|
| `order` | A rule with a start or end, or a standing rule |
| `day_report` | What a source says about one day. It never applies to later days |
| `standing_page` | A web page that stays up with no stated validity |

The build checks that each record is complete and consistent, and rejects text that was saved with the wrong encoding. It cannot check that a notice is true.

`last_checked_at` records when a person approved the draft, not a fresh check of the source.

**Edit the JSON files only in VS Code or with these scripts.** Windows PowerShell 5.1 commands such as `Get-Content` and `ConvertTo-Json` can garble Hindi text.

After any change to `data/notices.json`, run `python scripts/build_db.py` and `sam build` again. Until then, the app keeps serving the old data.

## API

| Request | Returns |
|---|---|
| `GET /api/health` | Status and number of notices |
| `GET /api/segments` | Road segments in travel order |
| `GET /api/check?segment=atal-tunnel&date=2026-12-16&vehicle=4x2` | Result, notices and conflicts |

Bad input returns 400. A missing database returns 503, never an empty answer.

## Limitations

- Coverage is only what a person has entered, for one road.
- Each check covers one segment. Users must check every segment along their route.
- Dates are matched by day. Times such as "from 4 PM" are shown but not calculated.
- A day report is not a forecast, so future dates are often "Uncertain".
- Rules usually concern tourists. Residents, permits, snow chains and heavy vehicles are not modelled.
- The page is in English. Source quotes may be in Hindi.

## AI tools

Claude (Anthropic) was used for research, code, tests, documentation and drafting notices. A person must check each notice before the app uses it.
