# Staff guide

Alma Tools runs Alma workflows from your browser. Choose a tool from the menu, fill in its form, and the page shows the result. Every use of a tool is a **run**. Runs are listed in the **Recent runs** menu at the top of every page (and on its **All recent runs** page), so you can leave a long run and come back to it later. The **API keys** page shows whether Alma Tools can reach Alma Sandbox and Production.

## Sandbox and Production

Alma Tools runs on two servers, one per Alma environment:

- **Test:** `https://lsp-test.library.ualberta.ca/alma-tools` works on the **Sandbox**. Try new tools and new kinds of records here first.
- **Production:** `https://lsp.library.ualberta.ca/alma-tools` works on **Production**, the live catalogue. Only use it once you've tried the same thing on the test server.

Each server has its own user list, Rules page settings and run history: a rule changed on the test server isn't changed on the production server.

A coloured stripe under the top bar always says which data you are looking at or about to change: yellow **SANDBOX** (test data) or red **PRODUCTION** (the live catalogue). On the production server the top bar is red on every page. There's no way to switch environments within a server, so you can't change the wrong one by accident.

Alma Tools asks Alma which environment each API key really belongs to. If a key was set up in the wrong place, for example a Production key on the Sandbox line, runs stop before anything is read or changed, and the **API keys** page shows a red ✗ next to that key. Tell the administrator. A successful check is reused for a day, but a key that changes is checked again on the next run. Its **Check the keys now** button checks straight away.

## Who can use Alma Tools

Who can use Alma Tools is decided by an Active Directory group on each server: IT adds or removes people in the group, and there's no Users page.

If a server is set up without the group, its **Users** page lists everyone who can use Alma Tools, at one of three levels:

- **Users** can use every tool.
- **Admins** can also add people, make them admins, make admins back into users, and remove people.
- **Owners** are set by the server administrator. They can do everything an admin can, and can't be changed on the page.

Nobody can change their own access. Every change is recorded with who made it. To give a colleague access, ask any admin; type their campus username exactly as sign-in shows it (for example their CCID).

## Tools that change Alma

Tools marked **can change Alma** never save straight away:

1. The first step only reads and checks. The page shows what would change, with removed lines in red (`-`) and added lines in green (`+`).
2. To save, tick **Yes, I've checked the changes above** and press the red button.
3. Just before saving, the tool reads the record again. If someone changed it in Alma in the meantime, nothing is saved, and you're asked to run the check again.
4. After saving, the tool compares Alma's copy of the record with the changes. If Alma answered "saved" but didn't keep some of them, the page says so in red and lists them.

**Records linked to the Community Zone** (for example records that came from SFX) can't be changed this way: their fields come from the Community Zone, and Alma doesn't keep changes made to them in our catalogue. The tools still check them and show the corrections that would be needed, but offer no save button (the spreadsheet tools skip them).

Only the person who ran the check can save its changes, and only once. Every save is recorded in the audit log with your name.

### Spreadsheet tools

Ceased Title, Title Change, ISSN Update and Frequency Change take a spreadsheet (`.xlsx` or `.csv`) with headings in row 1; each tool's page lists the headings it needs (capitals and extra spaces don't matter). The first step reads every record and shows a table of rows (**Will change**, **No change needed**, **Skipped** with the reason, or **Problem**) and every change, and gives you `plan.xlsx` to keep. Saving then works record by record: a record someone changed since the check is skipped, a failure doesn't stop the others, and `results.xlsx` lists what happened to each. Running the same spreadsheet twice doesn't add anything twice.

**MMS IDs in Excel:** format the MMS ID column as **Text** before typing or pasting IDs. Excel keeps only 15 digits of a number, so a long MMS ID stored as a number has already been changed; the tool refuses such a sheet rather than edit the wrong records.

### NLM options

Several tools come from the National Library of Medicine and can follow NLM's local practice (995 review stamps, NLM Unique IDs in 035 $9, MEDLINE checks, local 9XX fields...). Where these are still offered they are checkboxes marked **(NLM practice)** and are off unless you tick them. The serials tools no longer offer them, because the Serials cataloguers want none of them.

## Rules page

The **Rules** page (in the menu) holds the cataloguing rules the Bib Validator and the OCLC tools follow, so cataloguers can change them without a programmer. Anyone who can use Alma Tools can change them, and a change counts from the next run.

- **Profiles:** each area (Bib Validator, OCLC to Alma) has named sets of rules. **UAL** is the default; copy it to make one for a special project (e.g. different agencies or languages), then choose that profile on the tool's form. The default profile can't be deleted, but another profile can be made the default.
- **Editing:** press **Edit** next to a profile. Lists of codes are comma-separated. Tables have three empty rows for new lines; tick **Delete rule** and save to delete a line (what happens to the fields a rule matches is set in its own columns, e.g. **Do**: remove or report). If something is wrong, nothing is saved and the problem is shown next to it.
- **Field rules** (used in several tables): a tag (`650`, or `6XX` / `9XX` for a range), indicators (`_` means blank; empty means any), and optionally a subfield test, e.g. $2 *is not* `lcgft, rvmgf` or $5 *has*. Values are compared without capitals and without a final period.
- **History:** every change is listed at the foot of the page with who made it, and any earlier version of an area can be restored (version 0 is the rules as first set up). Each run shows which profile and version it used.
- If two people edit at once, the second save is refused and they're asked to reload, so nobody's change is lost silently.

## The tools

### Basic Connection
Reads one record and shows its title. Use it to check that Alma Tools can reach Alma, for example after the administrator sets up a new API key. Nothing in Alma is changed.

### Bib Validator
Checks one bib record against several hundred cataloging rules: 008 bytes, indicators, required subfields, field consistency and more. It sorts the problems into:

- **Can be fixed automatically**: the tool knows the fix, and you see it before anything is saved.
- **Needs a cataloger**: the problem needs a person's judgment.

**Rules profile:** **UAL** (the default) follows our cataloguers' rules on the Rules page; **NLM (original rules, unchanged)** runs the National Library of Medicine's rules exactly as they wrote them, for comparison.

With the UAL rules, NLM-only checks (035 $9, 060, 042 and encoding level, MeSH and genre/008 pairs) are switched off, 999 fields (Workflows holdings) are ignored, and 040 $b is reported rather than changed. On top of NLM's checks, UAL's rules check subject headings' second indicators, 655 indicators and $2 codes, that a record has a 6XX at all, that it has the vocabularies listed (e.g. LCSH, or RVM for French records), the "if … then …" pairs for books (Leader/06 a or t): 008/24-27 m with 655 "Academic theses" and a 502, b with a 504, 6 with a 6XX $v containing "comic" (all both ways); 008/18-21 a needs a 300 $b, b goes with a 300 $b containing "map" (both ways); 008/22 a, b, c, d or j needs a 6XX $v containing "juvenile"; a 655 with 1st indicator blank and more than one $a, and remove fields when the fix is saved: 653, 654, 662, 688, 69X without $5 CaAEU, 6XX with 2nd indicator 3 or 4 (1, LC children's headings, is accepted), 600–651 with 2nd indicator 7, and 655 _7 whose $2 isn't an accepted genre code (lcgft, rvmgf, aat, rbmscv, homoit and the RBMS codes rbbin, rbgenr, rbpap, rbpri, rbprov, rbpub, rbtyp). 656 and 657 _7 are kept. All of these can be changed on the Rules page. If a suggested fix looks wrong for our practice, don't save it, and report it.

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
Spreadsheet headings: **MMS ID**, **Ceased date** (how the last issue is described, e.g. `v. 50, no. 4 (Dec. 2024)`; it must contain a 4-digit year). For each record: 008/06 becomes `d` and 008/11-14 the ceased year, the open date range in 260/264 $c and $3 is closed (`2015-` becomes `2015-2024`, `[2015]-` becomes `[2015]-2024`), and "ceased with ..." is added to the 362 (or a 362 is added).

### Title Change *(can change Alma)*
Spreadsheet headings: **Previous title MMS ID**, **New title MMS ID**, and optionally **Ceased date**. The previous title gets a 785 (Continued by) link to the new title and, with a ceased date, is marked ceased as Ceased Title does; the new title gets a 780 (Continues) link back, unless it already has a 780. The links carry the other record's title ($t), ISSN ($x), and LCCN and OCLC number ($w). If one record appears in two rows (A→B, then B→C), both changes are made and it's saved once.

### ISSN Update *(can change Alma)*
Spreadsheet headings: **MMS ID**, **Print ISSN**, **Electronic ISSN**, **Linking ISSN** (any of the three may be empty). The record's format decides which ISSN is its own: electronic if 006/00 is `m`, 008/23 is `o` or 337 $a is "computer", otherwise print. The record keeps a single 022 with its own ISSN in $a. The linking ISSN goes in a 023 with first indicator 0 (`023 0_ $a 1234-5678`), including one moved from an old 022 $l. The other format's ISSN goes in a 776 $x: an existing 776 for that format ("Print version:" or "Online version:" in $i) gets the ISSN, otherwise a `776 08 $i Online version: $t <title> $x ...` is added. A second 022, or an other-format ISSN in 022 $y, moves to the 776. ISSNs must look like `1234-567X`.

### Frequency Change *(can change Alma)*
Spreadsheet headings: **MMS ID**, **New Frequency** (e.g. Monthly, Quarterly, Bimonthly, Six issues a year, Nine times a year, 10 issues a year; the tool's page lists them all), **Effective Year**, and optionally **Source URL** (for your reference). The current 310 becomes a 321 with its dates closed the year before, a new 310 starts in the effective year, and 008/18-19 are set to match. Six, seven or eight issues (or times) a year are coded `b x`; nine, 10, 11 or 12 are coded `m x`. No 515 note is added.

### Batch Alma Sets *(can change Alma)*
Splits a large bibliographic set into itemized sets of at most the size you choose, named "<name> Batch 1", "Batch 2"... Give the **set ID** from Alma's Manage Sets page (not an MMS ID). You see the sets that would be made before any are created. The API key needs the Configuration read/write permission for this.

### OCLC to Alma – Book and – Journal *(can change Alma)*
Give an ISBN (Book) or ISSN (Journal). The tool checks whether Alma already has it, then picks the best WorldCat record that really has that number in its 020/022 $a (qualifiers such as "(pbk.)" are ignored; 022 $l doesn't count). How records are scored comes from the **OCLC to Alma** rules profile on the Rules page; with the UAL rules:

- only records catalogued in English (040 $b) are considered;
- points for the encoding level (blank, I, L or 1: 100; M: 90; 8: 80), for the cataloguing agency (DLC, NLC, NLM, BL: 50; add others for one run in **Extra cataloguing agencies**), and for fields (042 $a pcc/lccopycat/nlc: 50; an 050 or 055: 20, once even if the record has both);
- the 10- and 13-digit forms of an ISBN count as the same number;
- a tie goes to the record with the most fields.

The page shows the chosen record, every record looked at with its points, the fields the rules remove (e.g. 019, 029, 263, 856, all 69X and 9XX, 6XX with 2nd indicator 1, 2, 3 or 4, 6XX _7 whose $2 isn't lcgft, rvmgf, aat, rbmscv or homoit; tick **Don't remove the fields listed on the Rules page** to keep them), and the 090 call number. Once you confirm, it creates the record in Alma.

**Call number:** made as in MarcEdit: the 050 (or, if there's none, the 055) $a and $b are joined with a space, then the Rules page's find-and-replace list tidies it, e.g. `050 _4 $a D173 $b .E585 2019` becomes `090 __ $a D 173 E585 2019`. The whole call number goes in 090 $a and in the holding's 852 $h. An 050 in PR9180-9199.4, PQ3900-3919.3 or F1001-1145.2 (Canadian literature and history) gives way to the 055 when the record has one. A record with no 050 or 055, or whose 050/055 has no $b, is still created, with its holding and item, but the page (and the Print batch's sheets, in the **Check** column) says what to tidy in Alma.

**Holding and item:** give a **barcode**, **library** and **location** (codes or names) and a holding and an item are created with the bib; leave all three empty for the bib only. A holding is never made without its item: if the item can't be created, the holding is removed again. Material type and item policy come from the rules profile (UAL: Book, no policy) unless you give others. The holding's 852 1st indicator is 0 (Library of Congress). The item also gets Statistics Note 1 and a receiving date: the **Receiving date** you give (YYYY-MM-DD), or the day it's created. Everything is checked with Alma before you're offered the button, including whether the barcode is already used.

**Local note:** text in **Local note (590 $a)** is added to the new record as `590 __ $a <your text> $5 CaAEU` (the $5 comes from the rules), e.g. "University of Alberta copy in the Smith collection." Leave it empty for no 590.

**Already in Alma:** with the UAL rules the number is skipped and reported, and nothing is created. A rules profile can instead say to **add the holding and item to the existing record**: the item then goes on that record's holding for the same library and location, or on a new holding (with the record's 090 as call number) if it has none there. The existing bib itself isn't changed. This needs exactly one existing record, and a barcode, library and location; if Alma has the number on more than one record, it's skipped so you can choose by hand. Copy the UAL profile on the Rules page to make one for a project that works this way.

NLM options: NLM's field removals and its move of subject headings to 950; NLM's local fields. Needs an OCLC WorldCat Metadata API key; the page says so if there isn't one yet.

### OCLC to Alma – Print batch *(can change Alma)*
The same as the Book tool for a spreadsheet of books: headings **ISBN**, **Barcode**, **Library**, **Location**, and optionally **Material type**, **Item policy**, **Receiving date** (YYYY-MM-DD) and **590** (the 590 $a text, e.g. per collection), for rows that differ from the form. Each row gets its own holding and item, so one sheet can cover several libraries. Rows already in Alma are skipped (or, if the rules profile says so, get their item on the existing record, as for the Book tool), as are rows with a problem (a barcode already in Alma or used twice in the sheet, an unknown library or location...); `plan.xlsx` lists them all. Once you confirm, each book is created with its holding and item, and `results.xlsx` lists what happened. At most 200 rows at a time.

### OCLC to Alma – eBook batch *(can change Alma)*
A spreadsheet with an **eISBN** column (NLM's template with No., Book Title, Series, Edition, eISBN works as it is), plus the electronic collection ID, service ID and library code for the portfolios. eISBNs already in Alma are skipped; for the others you see the WorldCat record that would be used. Once you confirm, each gets a bib record and a portfolio (linked by the DOI from WorldCat's 856, when there is one). The record is chosen and cleaned up with the rules profile you pick, as for the Book tool, but no call number is made. A **Local note (590 $a)** is added to every record in the batch.

## When something goes wrong

- **The form shows a message under a field:** correct it and press the button again.
- **"No API key is configured":** the administrator needs to set up the key for that environment.
- **"Alma returned HTTP 401/403":** the API key is missing a permission (the message names which). Tell the administrator.
- **"Alma refused the catalog search (SRU)":** Alma's catalog search isn't turned on. Unique Title Search needs it; the OCLC tools then can't check for duplicates (they say so). Tell the administrator.
- **"OCLC isn't set up yet":** the OCLC tools need a WorldCat Metadata API key. Tell the administrator.
- **A run says it stopped without finishing:** the server probably restarted. Run the tool again.
- **Anything else:** open **Progress log** on the run page and send it, with the run's address, to the administrator.
