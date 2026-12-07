---
document_id: KB-102
title: حل مشكلة توقف الطابعة عن الطباعة أو تعليق مهام الطباعة
category: Hardware
subcategory: Printer
language: ar
source_url: https://intranet.company.local/kb/KB-102
last_updated: 2026-11-22
access_groups: all_employees
approved: true
---

# حل مشكلة توقف الطابعة عن الطباعة أو تعليق مهام الطباعة

استخدم هذا الدليل عندما لا تستجيب الطابعة المكتبية أو تبقى المستندات عالقة في قائمة انتظار الطباعة (Print Queue).

## خطوات الحل

1. تأكد من أن الطابعة متصلة بالكهرباء والشبكة، ولا توجد رسالة خطأ أو انحشار ورق (Paper Jam) على شاشة الطابعة.
2. افتح **Settings > Bluetooth & devices > Printers & scanners** واختر الطابعة المطلوبة ثم اضغط **Open print queue**.
3. قم بإلغاء جميع المستندات العالقة عبر **Printer > Cancel All Documents**.
4. أعد تشغيل خدمة الطباعة: افتح `services.msc`، ابحث عن **Print Spooler**، واضغط بزر الفأرة الأيمن ثم اختر **Restart**.
5. تأكد من أن الطابعة مضبوطة كطابعة افتراضية (Set as default) وحاول طباعة صفحة اختبار (Print Test Page).
