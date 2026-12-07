---
document_id: KB-002
title: Microsoft Outlook Not Opening or Stuck on Loading Profile
category: Software
subcategory: Email
language: en
source_url: https://intranet.company.local/kb/KB-002
last_updated: 2026-11-20
access_groups: all_employees
approved: true
---

# Microsoft Outlook Not Opening or Stuck on Loading Profile

Use this guide when Microsoft Outlook fails to launch, crashes on startup, or remains stuck on "Loading Profile".

## Resolution Steps

1. Close all Microsoft Office processes via **Task Manager** (`Ctrl + Shift + Esc`): select `OUTLOOK.EXE` and click **End task**.
2. Launch Outlook in Safe Mode: press `Win + R`, type `outlook.exe /safe`, and press **Enter**.
3. If Outlook opens in Safe Mode, disable problematic add-ins via **File > Options > Add-ins > Manage: COM Add-ins > Go**, uncheck third-party add-ins, and restart Outlook normally.
4. Clear the Outlook navigation pane by pressing `Win + R` and running `outlook.exe /resetnavpane`.
5. If the issue persists, open **Control Panel > Mail (Microsoft Outlook) > Show Profiles** and create a fresh Outlook profile.
