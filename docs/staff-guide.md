# Staff guide

Alma Tools runs Alma workflows from your browser. Choose a tool from the menu, fill in its form, and the page shows the result. Every use of a tool is a **run**. Runs are listed in the **Recent runs** menu at the top of every page (and on its **All recent runs** page), so you can leave a long run and come back to it later. The **API keys** page shows whether Alma Tools can reach Alma Sandbox and Production.

## Sandbox and Production

Each tool that talks to Alma asks which **Alma environment** to use:

- **Sandbox** is the default when both are set up. Try new tools and new kinds of records there first.
- **Production** is the live catalogue. Only use it once you've tried the same thing in the Sandbox.

Only the environments the administrator has set up an API key for are offered. If there is only one, it's chosen for you, and the coloured stripe described below shows which it is.

A coloured stripe under the top bar always says which data you are looking at or about to change: yellow **SANDBOX** (test data) or red **PRODUCTION** (the live catalogue). On a tool's form it changes as soon as you choose the environment, and the top bar turns red for Production.

Alma Tools asks Alma which environment each API key really belongs to. If a key was set up in the wrong place, for example a Production key on the Sandbox line, runs stop before anything is read or changed, and the **API keys** page shows a red ✗ next to that key. Tell the administrator. A successful check is reused for a day, but a key that changes is checked again on the next run. Its **Check the keys now** button checks straight away.

## Who can use Alma Tools

The **Users** page lists everyone who can use Alma Tools, at one of three levels:

- **Users** can use every tool.
- **Admins** can also add people, make them admins, make admins back into users, and remove people.
- **Owners** are set by the server administrator. They can do everything an admin can, and can't be changed on the page.

Nobody can change their own access. Every change is recorded with who made it. To give a colleague access, ask any admin; type their campus username exactly as sign-in shows it (for example their CCID).

## Tools that change Alma

Tools marked **can change Alma** never save straight away:

1. The first step only reads and checks. The page shows what would change, with removed lines in red (`-`) and added lines in green (`+`).
2. To save, tick **Yes, I've checked the changes above** and press the red button.
3. Just before saving, the tool reads the record again. If someone changed it in Alma in the meantime, nothing is saved, and you're asked to run the check again.

Only the person who ran the check can save its changes, and only once. Every save is recorded in the audit log with your name.

### Spreadsheet tools

**The serials tools (Ceased Title, Title Change, ISSN Update and Frequency Change) are switched off for now**, until the Serials cataloguers have reviewed them; they aren't in the menu. The descriptions below are for when they're switched back on.

Ceased Title, Title Change, ISSN Update and Frequency Change take a spreadsheet (`.xlsx` or `.csv`) with headings in row 1; each tool's page lists the headings it needs (capitals and extra spaces don't matter). The first step reads every record and shows a table of rows (**Will change**, **No change needed**, **Skipped** with the reason, or **Problem**) and every change, and gives you `plan.xlsx` to keep. Saving then works record by record: a record someone changed since the check is skipped, a failure doesn't stop the others, and `results.xlsx` lists what happened to each. Running the same spreadsheet twice doesn't add anything twice.

**MMS IDs in Excel:** format the MMS ID column as **Text** before typing or pasting IDs. Excel keeps only 15 digits of a number, so a long MMS ID stored as a number has already been changed; the tool refuses such a sheet rather than edit the wrong records.

### NLM options

Several tools come from the National Library of Medicine and can follow NLM's local practice (995 review stamps, NLM Unique IDs in 035 $9, MEDLINE checks, local 9XX fields...). These are checkboxes marked **(NLM practice)** and are off unless you tick them. Whether any of them should be used here is a cataloger's decision.

## The tools

### Basic Connection
Reads one record and shows its title. Use it to check that Alma Tools can reach Alma, for example after the administrator sets up a new API key. Nothing in Alma is changed.

### Bib Validator
Checks one bib record against several hundred cataloging rules: 008 bytes, indicators, required subfields, field consistency and more. It sorts the problems into:

- **Can be fixed automatically**: the tool knows the fix, and you see it before anything is saved.
- **Needs a cataloger**: the problem needs a person's judgment.

**Rule set:** use **Regular**. **IndexCat** applies NLM's extra rules for their IndexCat collection.

The rules come from the National Library of Medicine. Some, such as MeSH 655 terms, 035 $9 and local 9XX fields, are NLM practice and are being reviewed for local use. If a suggested fix looks wrong for our practice, don't save it, and report it.

### URL Redirect
Upload an Excel file (`.xlsx`) with a column of video URLs, with the headings in row 1. For each URL the tool:

1. converts it to its `watch=` form (`launch.asp?` becomes `watch=`), or writes `manual cleanup` if it can't;
2. follows it to its final address.

You download the spreadsheet with two added columns. In the results, `no redirect` means the URL doesn't redirect, and `no redirect (error: ...)` means it couldn't be checked. Addresses on the library's internal network are never followed. Nothing in Alma is changed.

### Record Download
Saves one bib record's XML: `<mms>_bib.xml` (exactly as Alma's API sends it) and `<mms>_marcxml.xml` (the MARC record on its own). Useful for looking at a record or trying changes on your own computer. Nothing in Alma is changed.

### Unique Title Search
Takes one record's title (245 $a $n $p, without the non-filing characters) and lists every other record whose 245 or 130 is the same once capitals, accents and punctuation are ignored, e.g. to decide whether a 130 qualifier is needed. It uses Alma's catalog search (SRU). Nothing in Alma is changed.

### Ceased Title *(can change Alma)*
Spreadsheet headings: **MMS ID**, **Ceased date** (how the last issue is described, e.g. `v. 50, no. 4 (Dec. 2024)`; it must contain a 4-digit year). For each record: 008/06 becomes `d` and 008/11-14 the ceased year, the open date range in 260/264 $c and $3 is closed, and "ceased with ..." is added to the 362 (or a 362 is added). NLM options: skip titles indexed in MEDLINE/PubMed; stamp the 995.

### Title Change *(can change Alma)*
Spreadsheet headings: **Previous title MMS ID**, **New title MMS ID**, and optionally **Ceased date**. The previous title gets a 785 (Continued by) link to the new title and, with a ceased date, is marked ceased as Ceased Title does; the new title gets a 780 (Continues) link back, unless it already has a 780. The links carry the other record's title ($t), ISSN ($x), and LCCN and OCLC number ($w). If one record appears in two rows (A→B, then B→C), both changes are made and it's saved once. NLM options: NLM UIs in the links, the 988, the 995.

### ISSN Update *(can change Alma)*
Spreadsheet headings: **MMS ID**, **Print ISSN**, **Electronic ISSN**, **Linking ISSN** (any of the three may be empty). The record's format decides which ISSN comes first: electronic if 006/00 is `m` or 337 $a is "computer", otherwise print. The record's 022 fields are replaced: the first has that format's ISSN in $a and the linking ISSN in $l, the second has the other format's ISSN. ISSNs must look like `1234-567X`. NLM options: find records by **NLM UI** (035 $9) instead of MMS ID; NLM's 022 $9/$7 format codes; the 995; removing "[updated]" from 260 $b.

### Frequency Change *(can change Alma)*
Spreadsheet headings: **MMS ID**, **New Frequency** (e.g. Monthly, Quarterly, Bimonthly, Irregular; the tool's page lists them all), **Effective Year**, and optionally **Continuous Publication** (yes/no) and **Note Override**. The current 310 becomes a 321 with its dates closed the year before, a new 310 starts in the effective year, and 008/18-19 are set to match. With Continuous Publication, a 515 note is added (Note Override replaces its standard text).

### Batch Alma Sets *(can change Alma)*
Splits a large bibliographic set into itemized sets of at most the size you choose, named "<name> Batch 1", "Batch 2"... Give the **set ID** from Alma's Manage Sets page (not an MMS ID). You see the sets that would be made before any are created. The API key needs the Configuration read/write permission for this.

### Copy Bib to Sandbox, Copy Authority to Sandbox, Copy Authority to Production *(can change Alma)*
Only available once a Production key is set up. Copy Bib to Sandbox copies a Production bib record with its holdings, items and portfolios into the Sandbox (the Sandbox needs the same libraries and locations). The authority tools copy one authority record either way. The copies get new IDs. Copying into Production is refused if Production already has a record with that ID.

### OCLC to Alma – Book and – Journal *(can change Alma)*
Give an ISBN (Book) or ISSN (Journal). The tool checks whether Alma already has it, then picks the best English-language WorldCat record that really has that number in its 020/022: full-level records and records from major agencies (LC, LAC, NLM, BL) first. It shows the chosen record and the others it looked at. Once you confirm, it creates the record in Alma, with a holding if you give a library code, a location code and a shelving scheme. NLM options: NLM's field removals (including 856 and 776) and its move of subject headings to 950; NLM's local fields. Needs an OCLC WorldCat Metadata API key; the page says so if there isn't one yet.

### OCLC to Alma – eBook batch *(can change Alma)*
A spreadsheet with an **eISBN** column (NLM's template with No., Book Title, Series, Edition, eISBN works as it is), plus the electronic collection ID, service ID and library code for the portfolios. eISBNs already in Alma are skipped; for the others you see the WorldCat record that would be used. Once you confirm, each gets a bib record and a portfolio (linked by the DOI from WorldCat's 856, when there is one).

## When something goes wrong

- **The form shows a message under a field:** correct it and press the button again.
- **"No API key is configured":** the administrator needs to set up the key for that environment.
- **"Alma returned HTTP 401/403":** the API key is missing a permission (the message names which). Tell the administrator.
- **"Alma refused the catalog search (SRU)":** Alma's catalog search isn't turned on. Unique Title Search needs it; the OCLC tools then can't check for duplicates (they say so). Tell the administrator.
- **"OCLC isn't set up yet":** the OCLC tools need a WorldCat Metadata API key. Tell the administrator.
- **A run says it stopped without finishing:** the server probably restarted. Run the tool again.
- **Anything else:** open **Progress log** on the run page and send it, with the run's address, to the administrator.
