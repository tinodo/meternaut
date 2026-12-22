# The weekly letter that repeated

16 to 22 December 2026. A record of one incident in the order it happened, with what was measured. Where something is not proved, it says so.

## In short

| | |
|---|---|
| What happened | The weekly letter "N decisions wait for an answer" reached the owner about 108 times between 12:56 and 14:44 local time on 16 December, once a minute. The owner stopped the function app by hand. |
| Cause | A check that decides whether a message already went read only the first 1,000 rows of a person's record of messages. Once the record was longer, the newest letter was not in the answer, and the next minute's round sent it again. |
| Fixed | On 17 December: the first change at 12:36 local time, a second one at 13:21. Both went live through the Hub action `cases`. |
| Since | Five days of rounds, 1,440 a day, none recorded as failed (13 of them logged a short network error to the table). No letter or card repeated. |
| Open | That the weekly letter goes once on the day that it is due again. Why the held cards were written. Whether to remove the held records. A switch that is still pulled. |

## What happened

| When | What |
|---|---|
| 12 December, 05:35 UTC | The storage service's own metrics show one write and one call that makes the table, every minute, in the storage account of the app. A request for advice had been made a few minutes earlier. |
| 15 December, about 05:40 UTC | A second write a minute begins. |
| 16 December, 12:56 | The weekly letter begins to arrive once a minute. |
| 16 December, 14:44 | The owner stops the function app. About 108 letters had arrived. |
| 17 December | The cause is found by reading the code and by replaying the ladder against a fake table service that answers as the real one does. Nothing in Azure is changed for this. |
| 17 December, 12:26 to 12:36 | The fix is deployed. For the minutes in between, four settings keep the letters, the cards and the ladder of the old code switched off, from 12:28 until the new files are published. The settings are given back at 12:36. |
| 17 December, 12:29 | The drift check, which was due while the app was stopped, runs when it starts. The release in the settings is the new one and the files are still the old ones, so the control `A-RELEASE` fails and the check pulls the switch `investigation`. |
| 17 December, 13:21 | A second change goes live. A round of the minute timer takes about 6.5 seconds, where it took about 22. |
| 17 December, 14:07 | The first hourly line of counts: 9,292 records for the two people on the list, 9,098 of them cards for advice, 9,080 held and 212 sent. |
| 22 December | The switch `investigation` is still pulled. The start page now says so to the people who may resume work. |

## The cause

The weekly letter goes when no weekly letter went in the last six days. The ladder decides that by reading the person's record of messages. A table service returns rows in the order of their keys and about 1,000 to a page, so the oldest rows come first. The read took the first page only. When the record was longer than that, the letter that had just gone was not in the answer, and the next minute's round sent it again.

The same read decided other things: whether a letter or a card had been tried, whether a card closes, the weekly budget of messages and the rule of one escalation letter a day. All of them were blind to the newest rows. The ladder, the card round and the letters were replayed against the fake table service with more than 1,000 rows, and with 1,100 and with 3,000 other rows the ladder sent 30 letters in 30 minutes where it sent one with 990.

What made the record long was held cards for advice, written about once a minute from 12 December. Why they were written is not proved. The reading error explains why a long record made every check blind. It does not explain what started the writes.

## What was changed

- A check reads the whole of the records of the kinds that it asks for, or it raises when the table holds more than it may read. A check that cannot read sends nothing and writes nothing, for that person only.
- The weekly letter is claimed before it leaves: once for each stretch of 15 minutes and once for each ISO week.
- No person is sent more than 12 messages in an hour. The next one is held and the switch `messages` is pulled, by "the message limit".
- A record is read from its stored form in 32 microseconds, where it took 766, because far more rows are read.
- Within one round the app keeps what it read of a record, and a read may follow 30 calls of the table where it followed 10.
- When a record is too long to read, the History says so in a note. Once an hour, in the seventh minute, it has one line, `mail.record`, that counts the records by kind and by status.
- Since 22 December a person with the role ops reads on the start page which switch is pulled.
- Since 22 December the History of a person says how many messages were sent to them each day, by kind: a message that repeats shows as its count on the day.

## What was measured

| | After the first change | After the second |
|---|---|---|
| A round of the minute timer | about 22 seconds | about 6.5 seconds |
| List reads of the table, a minute | about 254 | about 58 |
| Records written | none | none |

In the five days after 17 December the minute timer ran 1,440 rounds a day and the host recorded none as failed. The record of messages grew from 9,292 to 9,334 records: 36 held cards, which are three new requests with 12 tries each, the most that a card is tried, and 6 sent messages. Thirteen of the rounds logged that the table could not be reached (a network error). A round that cannot read sends nothing and writes nothing, so each of those 13 ended without a failure, and the next round came a minute later. The host of the function app restarted once, on 21 December at 16:01 UTC, after an unhandled socket error.

## How it was found

The owner saw the letters in an inbox. Nothing in Meternaut showed them: no page counted the messages that went, and the History did not count the records. Four things now do: the hourly line of counts, the limit of 12 messages an hour, the notice on the start page when a switch is pulled, and the History of each person, which says how many messages were sent to them each day, by kind.

## What the deploy showed

- A Flex Consumption app refuses the settings that switch one function off (`AzureWebJobs.<name>.Disabled` is "not allowed"). The old code was made quiet with four settings that the template sets: `MAIL_SENDER`, `TEAMS_CARDS_QUEUE`, `INVESTIGATE` and `STUDY`.
- A template run leaves a stopped app stopped, and publishing the files to a stopped Flex Consumption app is unreliable. The app has to run for the publish.
- A drift check that runs when the release in the settings and the files differ fails and pulls the switch `investigation`. The Operate page says what to do when an app is started again.

## What is open

- That the weekly letter goes once on the day that it is due again. None had gone by 22 December. Six days had passed since the last one, and the rule that no weekly letter goes within a day of another escalation letter decides the day.
- Why the held cards were written from 12 December.
- The 9,116 held records are still in the table. Removing them is a decision of the owner.
- The switch `investigation` was pulled by the drift check on 17 December and was still pulled on 22 December. A person releases it.

## Where to read more

- [The changelog](../../CHANGELOG.md), the entries of 17 and 22 December, with the measurements.
- [Proposal 30, item 23](../proposals/30-escalation.md): the rule that a message is never sent on a part of a record.
- [Rule 38 (g)](../../AGENTS.md): what the deploy of a fix over unsafe code has to do.
- [Operate](https://tinodo.github.io/meternaut/operate.html): the four switches and what to do when something goes wrong.
