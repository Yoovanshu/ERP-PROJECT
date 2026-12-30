# Documentation

Start with the overview. It needs no technical background. The other pages go one level deeper each.

| Page | What it answers |
|---|---|
| [Project overview](overview.md) | What problem this solves, for whom, what was built, and what is not proven yet |
| [Architecture](architecture.md) | How the code is organised, and what happens when someone presses a button |
| [Key decisions](decisions.md) | Why it was built this way, and what each choice costs |
| [Security](security/README.md) | Sign-in, roles, private files, the audit log |
| [Permission matrix](security/permission-matrix.md) | Exactly what each role may do. The tests read this page |
| [Privacy](privacy.md) | How the system handles personal data under India's DPDP Act |
| [Testing and results](testing.md) | How it was checked, with the measured numbers |
| [Running it on a server](deployment.md) | The production stack, setup and backups |
| [Glossary](glossary.md) | The words used in this project, in plain English |

## The code, folder by folder

| Folder | Page |
|---|---|
| The 18 features | [modules/](../modules/README.md) |
| Accounts, roles, approvals, audit log | [core/](../core/README.md) |
| The portals | [portals/](../portals/README.md) |
| The design system | [ui/](../ui/README.md) |
| Settings | [config/](../config/README.md) |
| Containers and server files | [docker/](../docker/README.md), [deploy/](../deploy/README.md) |
| Tools | [scripts/](../scripts/README.md) |
| Starting data | [seed/](../seed/README.md) |
