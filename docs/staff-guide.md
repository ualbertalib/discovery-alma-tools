# Staff guide

Alma Tools runs Alma workflows from your browser. Choose a tool from the menu, fill in its form, and the page shows the result. Every use of a tool is a **run**. Runs are listed under **Recent runs** on the menu page, so you can leave a long run and come back to it later.

## Sandbox and Production

Each tool that talks to Alma asks which **Alma environment** to use:

- **Sandbox** is the default, and everyone can use it. Try new tools and new kinds of records there first.
- **Production** is only offered to people the administrator has listed. If you need it, ask.

The run page always shows which environment a run used, and the top bar turns red for Production.

Alma Tools asks Alma which environment each API key really belongs to. If a key was set up in the wrong place, for example a Production key on the Sandbox line, runs stop before anything is read or changed, and the menu page shows a red ✗ next to that key. Tell the administrator. A successful check is reused for a day, but a key that changes is checked again on the next run. The menu's **Check the keys now** button checks straight away.

## Tools that change Alma

Tools marked **can change Alma** never save straight away:

1. The first step only reads and checks. The page shows what would change, with removed lines in red (`-`) and added lines in green (`+`).
2. To save, tick **Yes, I've checked the changes above** and press the red button.
3. Just before saving, the tool reads the record again. If someone changed it in Alma in the meantime, nothing is saved, and you're asked to run the check again.

Only the person who ran the check can save its changes, and only once. Every save is recorded in the audit log with your name.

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

## When something goes wrong

- **The form shows a message under a field:** correct it and press the button again.
- **"No API key is configured":** the administrator needs to set up the key for that environment.
- **"Alma returned HTTP 401/403":** the API key is missing a permission. Tell the administrator.
- **A run says it stopped without finishing:** the server probably restarted. Run the tool again.
- **Anything else:** open **Progress log** on the run page and send it, with the run's address, to the administrator.
