# The optional audit phase

When the last module is in main, DMAOS asks the owner one question:

> ALL MODULES COMPLETED. PROCEED WITH OPTIONAL AUDIT PHASE?

With a yes, AI auditors read the finished code and report what is wrong with it. With a no, nothing happens and the board does not ask again. Nothing ever starts by itself: an audit costs time and money.

## Run it

1. On the board: `board audit start --owner` (or `board audit skip --owner`)
2. On your PC, in the DMAOS folder: `docker compose --profile audit up -d --build`
3. In the folder `audit/agent`, start Claude Code and say: `start 3 auditors` (up to 9)
4. See what they found, the worst first, and which files nobody reviewed: `board audit --owner`. The dashboard shows it too.
5. Decide on each finding: `board audit show F1 --owner`, then `accept` or `dismiss`. A whole grade at once: `board audit accept high --owner`

An accepted finding becomes a request to the board: an agent plans the fix, you approve the plan, and it is built and reviewed like all other work.

Something the auditors should look at first? `board audit start --note "look at the payments first" --owner`

Finished? `docker compose --profile audit stop auditors`

## Fresh eyes

The auditors work in a container of their own. They get a clean copy of main, and their task. They do not know who wrote the code, what the agents said about it, or what the board thinks of it.

| They can | They cannot |
|---|---|
| read every file of the copy, and search in it | change it: the copy is read-only |
| send one report with everything in it | reach the internet, the board, or your PC's network |
| look at each other's part of the code | write another auditor's report |

The container has no network, no rights, no root, and a read-only disk. The files are split evenly, so every auditor reads its own part completely.

## A finding

Each one has a grade (critical, high, medium, low), the file, the exact line, what is wrong, and how to fix it. Wherever possible it also has an example:

```
F1 HIGH: A negative amount gives money back
  shop/orders.py:2
  run:       from shop.orders import total; print(total(12, -5))
  it printed: -60
  should be: !ValueError          (! means: an error with this name)
```

The board trusts none of it. It looks up the quoted line, and it **runs the example itself**, in the sandbox where it runs all checks, on the version the auditor read:

- **proven:** the wrong result really came out.
- **refused:** something else came out. The auditor gets the real output and can correct the report. You are not bothered with it.
- **seen:** there is no example, because some things cannot be shown with one (a password in the code, a rare timing problem). The board only checked that the line is there. An example that cannot be run at all counts as seen too, and `show` says why.

Two auditors found something in the same place? That is one finding, and `show` prints what each of them wrote (`also: ...`). Two issues of one auditor stay two findings, and nothing is added to a finding you have already decided on.

When everything is in main again, the board runs the examples on the new version. A proven finding is **FIXED, proven** only when "should be" comes out. Otherwise it says STILL THERE, also when the code was changed. Only files that changed have to be reviewed again; `board audit start --all --owner` gives out all of them.

## Not reviewed is said

A file counts as reviewed only when an auditor has read it completely and sent its report after that. All others are listed as **NOT REVIEWED**. That matters because an AI auditor can stop early, or be stopped by its model's own safety filter. An auditor that was stopped is not started again with other words: its files stay on the list, and you can see it.

To go on with the files that are left, begin with `board audit start --owner` again, then steps 2 and 3. The new start gives out only those files; without it the auditors get the old list, and you pay for some files twice.

## Limits

- The board can prove what the code does. It cannot know what you wanted: whether "should be" is right is your decision. `show` prints your spec for that file, if there is one.
- Finding nothing does not prove that there is nothing.
- Examples run with the tools in the image, without internet, for at most 30 seconds. Missing packages: `DMAOS_EXTRA_PACKAGES` in the `.env` file.
- Left out: generated and minified files, lock files, pictures, installed packages, and files over 400,000 characters.
