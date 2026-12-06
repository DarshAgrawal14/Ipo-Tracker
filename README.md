# IPO Tracker

Mainboard IPOs with GMP and QIB / NII / RII subscription. Static page (docs/) + a scraper that refreshes docs/ipos.json.

## Run locally
    pip install requests pandas lxml beautifulsoup4 html5lib
    python scraper.py            # writes docs/ipos.json (add --debug to see table columns)
    cd docs
    python -m http.server        # open http://localhost:8000

## Host free (GitHub Pages + Actions)
1. Create a PUBLIC GitHub repo (e.g. ipo-tracker), then in this folder:
       git init
       git add .
       git commit -m "first version"
       git branch -M main
       git remote add origin https://github.com/YOURNAME/ipo-tracker.git
       git push -u origin main
2. Settings -> Pages -> Deploy from a branch -> main -> /docs -> Save.
3. Actions tab -> "Update IPO data" -> Run workflow (test).
   If the push fails: Settings -> Actions -> General -> Workflow permissions -> Read and write.
4. Site: https://YOURNAME.github.io/ipo-tracker/

## Switching sources
Top of scraper.py: GMP_SOURCES and SUBS_SOURCES. The GMP source dropdown on the page switches between them.
diag.py prints what a page returns if a parser stops working after a site change.
