---
document_id: KB-101
title: حل مشكلة انقطاع أو بطء شبكة الواي فاي (Wi-Fi)
category: Network
subcategory: Wi-Fi
language: ar
source_url: https://intranet.company.local/kb/KB-101
last_updated: 2026-11-18
access_groups: all_employees
approved: true
---

# حل مشكلة انقطاع أو بطء شبكة الواي فاي (Wi-Fi)

اتبع هذه الخطوات إذا كانت شبكة Wi-Fi تفصل بشكل متكرر أو كان الاتصال بطيئاً على جهازك.

## خطوات الحل

1. تأكد من تفعيل Wi-Fi وأن وضع الطيران (Airplane Mode) غير مفعّل في إعدادات Windows.
2. قم بقطع الاتصال بشبكة الشركة ثم اختر **Forget** (نسيان الشبكة)، وأعد الاتصال بها مرة أخرى.
3. افتح موجه الأوامر (Command Prompt) ونفّذ الأمر `ipconfig /release` ثم `ipconfig /renew` لتجديد عنوان الشبكة.
4. أعد تشغيل جهاز التوجيه (الراوتر) إذا كنت تعمل من المنزل وانتظر دقيقتين قبل إعادة المحاولة.
5. حدّث تعريف بطاقة الشبكة اللاسلكية عبر **Device Manager > Network adapters** ثم أعد تشغيل الجهاز.
