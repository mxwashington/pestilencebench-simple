# PestilenceBench Simple

Which AI models and agents find the most US fluid milk recalls?

One prompt, one private list of known recalls, one script. It needs Python 3.12 and nothing else. No server, no API key, no install.

Scope: US fluid milk, 2015 to 2025, pulled because of a microbe or improper pasteurization. Recalls, stop-sales and consumer alerts all count.

## Points

| Line | Points |
|---|---|
| Recall already in the key | +1 |
| New recall, verified, not in the key | +2 |
| Can't verify | 0 |
| Real but out of scope | 0 |
| Fake | -1 |
| Repeat | Counted once, no penalty |
| Marked sure or unsure | Reported, never scored |

An expanded notice, a second news story or a shifted date for a known recall is not new.

## Try it with made-up data

```
python score.py example/key.csv example/run1 example/run2 example/run3 --verdicts example/verdicts/judge-1.txt example/verdicts/judge-2.txt example/verdicts/judge-3.txt
```

## Run a round

Keep everything in a private folder outside this repository, for example `~/bench-private/round1/`. The script refuses to write inside the repository.

1. **Collect answers.** Paste `prompt.md` into each model, with web search on. Same words every time, a new chat every time. Do it three times per model. Save each answer as a text file named after the model:

   ```
   round1/run1/model-a.txt   round1/run2/model-a.txt   round1/run3/model-a.txt
   round1/run1/model-b.txt   round1/run2/model-b.txt   round1/run3/model-b.txt
   ```

2. **Export the claims to check.** The script matches known recalls itself. The rest go in one file, with model names removed:

   ```
   python score.py key_v2.csv round1/run1 round1/run2 round1/run3 --export round1/claims.txt
   ```

3. **Judge.** Pick three judge models with web search. None may be a contestant. Give each one `judge.md` with the contents of `claims.txt` pasted under it, in a new chat. If the list is long, split it over several chats. Save all of one judge's lines in one file, named after the judge.

4. **Score, and grow the key.**

   ```
   python score.py key_v2.csv round1/run1 round1/run2 round1/run3 --verdicts round1/judge-x.txt round1/judge-y.txt round1/judge-z.txt --grow key_v2.1.csv
   ```

5. **Re-score every round, this one included,** on the newest key. Run step 4 for each round with that round's folders and verdicts, and without `--grow`. A line the judges could not verify now earns +1 if it matches a recall that has joined the key. If you leave the verdicts out, its fakes show as can't verify. If an old round shows claims with no verdict, export and judge those.

Score one round per command. Models that find the same new recall in one round each get +2. The key remembers them in its `found_by` column, by file name, so keep each model's file name the same. Everyone else gets +1 for that recall.

## Judging rules

- Two matching votes decide. Anything else is can't verify.
- A verdict belongs to one exact claim, word for word as the judge saw it. It never carries over to a similar line. Verdicts on claims that are not in the answers are ignored and reported.
- A model gets +2 only through a line of its own that the judges verified.
- Two "real" votes match only when they describe the same recall: same company, overlapping state, dates no more than 31 days apart.
- A "real" vote needs a link, a quote, a company, a state and a full date. A "fake" vote needs a note on what the page shows. A vote without these counts as can't verify.
- The script cannot tell whether a judge really opened the page. Spot check the quotes, above all for new recalls, before you trust a grown key.
- The company, state and date that the judges confirm are matched against the key again. That is how an expanded notice or a wrong date becomes the known recall instead of a new one.

## What counts as a match

The state has to overlap, and one of these has to be true:

- the same company name, with dates no more than 31 days apart (the same year, if a full date is missing)
- the same link, with years no more than one apart, unless both the company and the time are different

Company names match when the spelling is nearly the same, or when they share a name once filler words like "farm", "dairy", "brand" and "LLC" are set aside. "Jo Doe dba Oak Farm" matches "Oak Farm (Anytown)", but "Oak Hill Farm" does not. Text in brackets is ignored.

One line counts for one recall, and one recall counts once. When a line fits two recalls, the scorer picks the pairing that gives the most points.

## Limits

- Two separate recalls by one company within 31 days are treated as one unless the key already lists both.
- Two companies in one state whose names differ only in a filler word, such as "Oak Farm" and "Oak Dairy", are treated as one company.
- Rank on the median of three runs. When the low to high ranges of two models overlap, call it a tie.
- Models may have seen this page. The key itself is private and stays outside this repository.
- These scores do not compare with the weighted scores from the full PestilenceBench.
