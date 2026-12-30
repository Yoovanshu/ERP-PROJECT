# Project overview

## The problem

A university department runs on paper and spreadsheets. A student who needs a bonafide certificate fills in a form, collects signatures and comes back later.
A class moves, and someone messages every group. Two societies book the same hall. Marks travel by email. Nobody can say how many students are short of attendance without a day's work.

Each of these has a small tool that fixes it alone. The harder part is that they depend on each other:

- An elective decides whose attendance register a student is on.
- A moved class has to free one hall and take another.
- A certificate should be printed from details that somebody has checked.

So this is one system with one sign-in.

## Who uses it

| Person | What changes for them |
|---|---|
| Student | Timetable, attendance, marks, fees, documents and notices in one place, on a phone |
| Teacher | A register in a few taps, marks pasted from Excel, a class moved with the students told at once |
| Office staff | Queues with due dates instead of piles of forms, and letters that write themselves |
| The Dean | Live numbers, and a decision on the few things that need one |
| Programme coordinator | Their own programme only: electives, shortages, leave, locked marks |
| Public | Programmes, notices, events, and a way to check that a certificate is genuine |

## A story from start to finish

1. A student opens the Service Desk and asks for a bonafide certificate.
2. The system checks that the needed profile details have been verified. If not, it says what is missing.
3. The request goes to the people who must approve it, in order. Nobody can approve their own request.
4. On the last approval, the letter is written from a template, given a serial number and made into a PDF.
5. The student gets a notification and downloads it.
6. A bank scans the QR code on the letter. It sees that the document is genuine, and nothing more than the letter itself says.
7. If the certificate is withdrawn later, the same QR code says so.

## What was built

| | |
|---|---|
| Feature modules | 18 |
| Roles | 14 |
| Kinds of record in the project's own tables | 114 |
| Portals | 4 (student, faculty, office, administrator) and a public website |
| Automated tests | 3,566 |
| Largest load tested | 250 people at once, comfortably, on a 4-processor machine |

How these were measured is on the [testing page](testing.md).

## What is not proven

- **It is not live.** No real student or teacher has used it, so time saved is not measured.
- **All data is invented,** apart from the course list. Charts and counts in the screenshots show that the pages work. They say nothing about a real department.
- **It has not had an outside security audit.**
- **The privacy wording is a draft** that a lawyer has not approved.
- **It was checked at phone and tablet sizes in a desktop browser,** not on a range of real devices.

## What I would do next

1. Run a pilot with one feature, such as the Service Desk, and real users for one month.
2. Measure two numbers: days from request to certificate, and hours of office time per week.
3. Test with people who use screen readers.
4. Ask an outside company for a security test before going live.
