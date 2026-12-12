# Resume Tailor

A local web app that tailors a master resume to a job description and exports a matching .docx and .pdf.

The main rule: it never invents anything. Every line in the output comes from your master resume or from an item you approved on screen. The output looks exactly like your own resume, because it is rendered through your own .docx: same fonts, sizes, spacing, tab stops, bullets and header. Only the text changes.

![Export screen with the PDF preview](docs/screenshots/export.png)

## What you need

- **Windows, macOS or Linux** with Python 3.12+ (the start script installs it for you through [uv](https://docs.astral.sh/uv/))
- **LibreOffice** to make the PDF. Windows: `winget install TheDocumentFoundation.LibreOffice`. macOS: `brew install --cask libreoffice`. Linux: `sudo apt install libreoffice-writer`.
- **The fonts your resume uses**, installed on the computer. The app checks this and stops with the font's name if one is missing, instead of quietly swapping in another.
- **An OpenRouter API key** from <https://openrouter.ai/keys>. Free models work.
- **Your resume as a .docx**

## Setup

1. Clone the repo and open a terminal in it.
2. Put your resume at `data/master/` (for example `data/master/My_Resume.docx`) and set its name in `config/settings.toml` under `master_docx`. You can also upload it from the app later.
3. Start the app:

   **Windows (PowerShell)**

   ```powershell
   .\run.ps1
   ```

   If PowerShell refuses to run scripts: `powershell -ExecutionPolicy Bypass -File .\run.ps1`

   **macOS / Linux**

   ```sh
   ./run.sh
   ```

The script installs uv and the dependencies if needed, creates `.env` from `.env.example` on the first run, checks LibreOffice, your fonts, the API key and the resume, then starts the app and opens <http://127.0.0.1:8765/> in your browser.

On the first run, open `.env`, paste your key after `OPENROUTER_API_KEY=`, and run the script again.

To check the setup without starting anything: `uv run tailor doctor`.

`data/` and `.env` are git-ignored. Your resume, runs and key never leave your computer except for the text sent to OpenRouter for analysis and rewriting.

## Using it

**1. Master resume.** Import your .docx once. The app shows what it parsed (counts per section and the first words of each bullet) so you can check that every bullet sits under the right role. Fix facts here; this is the only source of content.

![Master resume](docs/screenshots/master.png)

**2. New application.** Paste a job description, with the company and role.

![New application](docs/screenshots/new.png)

**3. Fit and missing skills.** See your fit score, the matched and missing terms, and decide on each missing skill. Only what you mark "I have this" can be added, and only to a skills line, never to a bullet.

![Fit and missing skills](docs/screenshots/fit.png)

**4. Review bullets.** Your master text sits next to the tailored text with the changes highlighted. Accept, edit or revert each one. Edits are checked for new numbers, tools or skills.

![Review bullets](docs/screenshots/review.png)

**5. Export.** The app renders your .docx, converts it to PDF with LibreOffice, fits it to the page limit (2 pages by default) and runs the checks: same layout as the original, no invented content, no empty bullets, no em dashes, no heading stranded at the bottom of a page, fonts embedded. The preview shows the real PDF. Files are named like `Your_Name_Resume_Company.pdf`.

## Command line

```sh
uv run tailor serve --open          # start the app
uv run tailor doctor                # check LibreOffice, fonts, key, resume
uv run tailor import                # import data/master/*.docx and print what was parsed
uv run tailor summary               # print the parsed summary of the saved master
uv run tailor run samples/soc_analyst_jd.txt --company "Harborline Health" --role "SOC Analyst"
uv run tailor golden                # render the untailored master and compare it to the original, page by page
```

`tailor golden` needs `pdftoppm` from Poppler (Windows: `winget install oschwartz10612.Poppler`; macOS: `brew install poppler`; Linux: `sudo apt install poppler-utils`). It writes side-by-side images to `data/golden/`.

## How the output matches your resume

The app builds a template from your .docx once (cached under `data/master/template/`):

- Every paragraph of the original stays a paragraph with its own properties. Text is swapped in run by run, so bold labels, italic dates, right-aligned tab stops and bullet numbering stay as they were.
- Bold keywords are runs inside the original formatting, not new styles.
- A few things that only Word handles are normalized first, so LibreOffice lays the page out the way Word does. For example, a row of default tabs becomes one right tab stop at the text width.
- The golden test renders your master without changes and compares it to the original: the text must match and each page must be within 0.2% of the original's pixels at 150 dpi.

## Tests

```sh
uv run pytest
```

Tests that need LibreOffice are skipped when it is not installed. The golden test on your own resume is skipped when `data/master/` is empty; a synthetic resume (Alex Rivera, used in the screenshots) is always tested.

## Credit

This project started from [Customize-Resume](https://github.com/sanketmuchhala/Customize-Resume) by Sanket Muchhala. His original browser app is kept unchanged in `legacy/`. The four-step flow used here (analyze, strategize, apply, validate) and the resume JSON shape come from his work.
