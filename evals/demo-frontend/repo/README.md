# Hollow Lane seed swap

A small site for a street that shares saved seed. It needs Python 3.9 or newer and nothing else: no packages and no build step.

```bash
python3 serve.py 8000            # then open http://127.0.0.1:8000
python3 serve.py 8000 some/data  # the same pages with other data
python3 -m unittest discover -s tests
```

## Pages

| Address | File | What it is |
|---|---|---|
| `/` | `web/index.html`, `web/seeds.js` | The seeds that can be had |
| `/offer.html` | `web/offer.html`, `web/offer.js` | A form to add seeds |
| `/about.html` | `web/about.html` | How the swap works |

`web/app.css` is the one stylesheet. `DESIGN.md` says how screens should look.

## Data

| Request | Answer |
|---|---|
| `GET /data/seeds.json` | A list of offers: `seed`, `packets` and `member`, and sometimes `variety` and `sow`, the first and last month to sow as numbers from 1 to 12 |
| `GET /data/swaps.json` | Swaps for each month: `{"2030-01": 3, ...}` |
| `POST /api/offers` | Takes `seed`, `packets` and `member` as JSON. Answers 201, or 400 with `{"errors": {field: what is wrong}}` |
| `POST /api/reservations` | Takes `seed` and `name` as JSON. Answers 201 with the packets that are left, or 400, 404 or 409 with `errors` as above |

A name is what someone typed, and can have 80 letters. Offers and reservations live in memory until the server stops, so trying things out changes no file.

## Charts

`web/vendor/chartkit.js` draws bar charts: `chartkit.bars(element, {"2030-01": 3}, {name: "month"})`. Each bar gets `data-month`, or whatever `name` says.
