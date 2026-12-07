---
document_id: KB-003
title: Resolving Corporate VPN Connection Failures
category: Network
subcategory: VPN
language: en
source_url: https://intranet.company.local/kb/KB-003
last_updated: 2026-11-25
access_groups: all_employees
approved: true
---

# Resolving Corporate VPN Connection Failures

Follow these steps if the corporate VPN client fails to connect, times out, or drops immediately after authentication.

## Resolution Steps

1. Confirm your internet connection is active by opening a public website in your browser.
2. Restart the corporate VPN client completely (right-click the tray icon and select **Quit**, then reopen).
3. Flush your local DNS cache: open **Command Prompt** and run `ipconfig /flushdns`.
4. Switch between Wi-Fi and mobile hotspot briefly to rule out home router or ISP firewall blocking UDP port 443.
5. Verify your system date and time are set to **Set time automatically** in Windows Settings, as clock skew breaks VPN certificates.
