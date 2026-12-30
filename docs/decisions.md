# Key decisions

The choices that shaped the project, with the reason, the alternative, and what each one costs. No choice is free, so the cost is written down too.

## 1. One application, not many small services
**Why:** The department has no development team. One program is one thing to install, back up and understand.
**Instead of:** Microservices, where each feature is its own program. They suit large teams, and add network failures and extra servers.
**The cost:** The whole site is updated at once. Modules with clear borders keep it from becoming one tangled block.

## 2. Django
**Why:** Sign-in, forms, database changes and protection against common attacks come built in and are well tested.
**Instead of:** Flask or FastAPI, where those parts would be chosen and joined by hand.
**The cost:** Its way of doing things has to be learnt, and it is heavier than a small service needs.

## 3. Pages made on the server, not a JavaScript app
**Why:** The site is mostly forms and tables. Server-made pages load quickly, need no build step, and keep each rule in one place. HTMX and Alpine add the small interactive parts.
**Instead of:** React with a separate API, which means two programs to maintain.
**The cost:** Very interactive screens, such as drag and drop, would be harder to build.

## 4. PostgreSQL in production, SQLite on a laptop
**Why:** PostgreSQL can refuse an overlapping hall booking by itself, even if the code has a mistake. SQLite needs no installation, so anyone can try the project.
**Instead of:** MySQL, which has no direct equal of that overlap rule.
**The cost:** Two databases behave differently in places, so the tests have to run on both.

## 5. Wagtail for the public website only
**Why:** Editors get a friendly tool for text and pictures. Student data keeps its own rules and never passes through a page editor.
**The cost:** Two editing places, `/cms/` for the website and the portals for everything else.

## 6. Roles are given, not built into an account
**Why:** One person can teach, coordinate a programme and sit on a committee. Each role is a row with an optional scope ("only this programme") and optional dates, so it can end by itself.
**Instead of:** One "type" for each account.
**The cost:** Every check has to ask "does this role hold today, and for this programme?"

## 7. The administrator cannot read private data
**Why:** Running the system is no reason to read a student's grievance. The administrator manages accounts and settings, and opens no private file.
**Instead of:** One all-powerful account, which is simpler, and a bigger loss if it is stolen.
**The cost:** An administrator cannot look at a stuck record to help. Someone with the right role has to.

## 8. Two people for what is hard to undo
**Why:** A fee waiver, a PhD award and published placement figures each need a second person. The same goes for resetting someone's two-step sign-in.
**The cost:** If the second person is away, the request waits.

## 9. An audit log that shows tampering
**Why:** Each entry includes a fingerprint (a hash) of the one before it. Changing an old entry breaks every later link, and a daily check finds the break.
**Instead of:** A plain table, which anyone with database access could edit unseen.
**The cost:** A mistake in the log can only be explained by a later entry, never corrected.

## 10. Erasure means making a person anonymous
**Why:** A university must keep some records, such as marks and issued certificates. Names, contact details and files go, and the records stay without a person attached.
**Instead of:** Deleting rows, which would break totals and the audit log.
**The cost:** It is harder to build. Every module has to say what erasing means for its data, and a lawyer still has to agree.

## 11. A table and a worker, not Celery
**Why:** Emails and PDFs waiting to be made are rows in the database. They are saved together with the action that caused them, so none is lost, and one small program works through them.
**Instead of:** Celery with a message broker, which can handle far more, and is one more thing to run.
**The cost:** It would not suit hundreds of jobs a second. This site does not need that.

## 12. Hand-written CSS
**Why:** Every colour and size comes from one file of design tokens. Changing the palette is one edit, and light and dark themes come from the same tokens.
**Instead of:** Bootstrap or Tailwind, which give a faster start, a more common look and, with Tailwind, a build step.
**The cost:** Every component had to be made and tested here.

## 13. A simple method for the timetable
**Why:** The timetable is filled by placing one class at a time in the best free slot. It takes under a second, and a person can follow what it did.
**Instead of:** A solver that searches for the best possible timetable.
**The cost:** It does not promise a perfect answer. In 40 test runs it placed every class 34 times, and left one or two out in the other six. See the [timetable page](../modules/timetable/README.md).
