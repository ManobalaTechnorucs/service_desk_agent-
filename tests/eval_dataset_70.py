"""70-question English variation benchmark dataset for DeepEval and Pytest."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EvalQuestion:
    id: int
    tier: str
    question: str
    expected_topic: str
    expected_kb_id: str | None = None


EVAL_QUESTIONS_70: list[EvalQuestion] = [
    # 1. High-level professional English
    EvalQuestion(1, "professional_english", "My workstation has been experiencing significant performance degradation over the past few days. Could you recommend appropriate troubleshooting procedures?", "laptop_slow", "KB-001"),
    EvalQuestion(2, "professional_english", "I am encountering intermittent network connectivity issues despite maintaining a stable wireless connection.", "wifi_network", "KB-101"),
    EvalQuestion(3, "professional_english", "Microsoft Outlook appears to be experiencing synchronization failures with the mail server.", "outlook_email", "KB-002"),
    EvalQuestion(4, "professional_english", "My system becomes unresponsive whenever I launch multiple applications simultaneously.", "laptop_slow", "KB-001"),
    EvalQuestion(5, "professional_english", "I am unable to establish a secure VPN connection to the corporate network.", "vpn", "KB-003"),
    EvalQuestion(6, "professional_english", "Could you assist me in resolving persistent authentication failures?", "login_auth", None),
    EvalQuestion(7, "professional_english", "My device is experiencing unexpected system shutdowns without displaying any error notifications.", "hardware_shutdown", None),
    EvalQuestion(8, "professional_english", "I am encountering difficulties accessing the organization's shared network resources.", "shared_folder", None),
    EvalQuestion(9, "professional_english", "The printer is successfully connected to the network but fails to process submitted print jobs.", "printer", "KB-102"),
    EvalQuestion(10, "professional_english", "Microsoft Teams frequently becomes unresponsive during video conferences.", "teams", None),

    # 2. Normal English
    EvalQuestion(11, "normal_english", "My laptop is running very slowly. How can I fix it?", "laptop_slow", "KB-001"),
    EvalQuestion(12, "normal_english", "My Wi-Fi keeps disconnecting.", "wifi_network", "KB-101"),
    EvalQuestion(13, "normal_english", "Why am I not receiving emails in Outlook?", "outlook_email", "KB-002"),
    EvalQuestion(14, "normal_english", "My computer freezes when I open multiple applications.", "laptop_slow", "KB-001"),
    EvalQuestion(15, "normal_english", "I cannot connect to my office VPN.", "vpn", "KB-003"),
    EvalQuestion(16, "normal_english", "I am unable to log in to my account.", "login_auth", None),
    EvalQuestion(17, "normal_english", "My laptop keeps shutting down automatically.", "hardware_shutdown", None),
    EvalQuestion(18, "normal_english", "I cannot access the shared folder.", "shared_folder", None),
    EvalQuestion(19, "normal_english", "My printer is connected but not printing.", "printer", "KB-102"),
    EvalQuestion(20, "normal_english", "Microsoft Teams keeps crashing during meetings.", "teams", None),

    # 3. Basic English
    EvalQuestion(21, "basic_english", "My laptop is slow.", "laptop_slow", "KB-001"),
    EvalQuestion(22, "basic_english", "Internet not working.", "wifi_network", "KB-101"),
    EvalQuestion(23, "basic_english", "Outlook not opening.", "outlook_email", "KB-002"),
    EvalQuestion(24, "basic_english", "Computer stuck.", "laptop_slow", "KB-001"),
    EvalQuestion(25, "basic_english", "VPN not connecting.", "vpn", "KB-003"),
    EvalQuestion(26, "basic_english", "Cannot login.", "login_auth", None),
    EvalQuestion(27, "basic_english", "Laptop turning off.", "hardware_shutdown", None),
    EvalQuestion(28, "basic_english", "Folder not opening.", "shared_folder", None),
    EvalQuestion(29, "basic_english", "Printer not working.", "printer", "KB-102"),
    EvalQuestion(30, "basic_english", "Teams not working.", "teams", None),
    EvalQuestion(31, "basic_english", "Screen black.", "hardware_display", None),
    EvalQuestion(32, "basic_english", "Sound not coming.", "hardware_audio", None),
    EvalQuestion(33, "basic_english", "Mouse not moving.", "hardware_mouse", None),
    EvalQuestion(34, "basic_english", "Laptop very hot.", "hardware_thermal", None),
    EvalQuestion(35, "basic_english", "Password not working.", "login_auth", None),

    # 4. Grammatically incorrect English
    EvalQuestion(36, "grammatically_incorrect_english", "My laptop working very slow what do?", "laptop_slow", "KB-001"),
    EvalQuestion(37, "grammatically_incorrect_english", "Internet is coming and going continuously.", "wifi_network", "KB-101"),
    EvalQuestion(38, "grammatically_incorrect_english", "Why my outlook not getting mails?", "outlook_email", "KB-002"),
    EvalQuestion(39, "grammatically_incorrect_english", "Computer getting hang when I open software.", "laptop_slow", "KB-001"),
    EvalQuestion(40, "grammatically_incorrect_english", "VPN not connect from yesterday.", "vpn", "KB-003"),
    EvalQuestion(41, "grammatically_incorrect_english", "I put correct password but not login.", "login_auth", None),
    EvalQuestion(42, "grammatically_incorrect_english", "Laptop automatically off again again.", "hardware_shutdown", None),
    EvalQuestion(43, "grammatically_incorrect_english", "Shared folder showing cannot access.", "shared_folder", None),
    EvalQuestion(44, "grammatically_incorrect_english", "Printer connected but paper not coming.", "printer", "KB-102"),
    EvalQuestion(45, "grammatically_incorrect_english", "Teams meeting going but suddenly closing.", "teams", None),
    EvalQuestion(46, "grammatically_incorrect_english", "My system taking too much time for start.", "laptop_slow", "KB-001"),
    EvalQuestion(47, "grammatically_incorrect_english", "I restart many time still same problem.", "ambiguous", None),
    EvalQuestion(48, "grammatically_incorrect_english", "Yesterday working today not working why?", "ambiguous", None),
    EvalQuestion(49, "grammatically_incorrect_english", "When opening chrome laptop getting stuck.", "laptop_slow", "KB-001"),
    EvalQuestion(50, "grammatically_incorrect_english", "I cannot able to open my files.", "shared_folder", None),

    # 5. Arabic-influenced English
    EvalQuestion(51, "arabic_influenced_english", "Please check my laptop, it is very slow today.", "laptop_slow", "KB-001"),
    EvalQuestion(52, "arabic_influenced_english", "I have problem in my computer, can you help me?", "ambiguous", None),
    EvalQuestion(53, "arabic_influenced_english", "The internet is not working with me.", "wifi_network", "KB-101"),
    EvalQuestion(54, "arabic_influenced_english", "I cannot enter to my account.", "login_auth", None),
    EvalQuestion(55, "arabic_influenced_english", "My email is not coming since morning.", "outlook_email", "KB-002"),
    EvalQuestion(56, "arabic_influenced_english", "Kindly solve this problem for me.", "ambiguous", None),
    EvalQuestion(57, "arabic_influenced_english", "The laptop is making problem every day.", "ambiguous", None),
    EvalQuestion(58, "arabic_influenced_english", "I am trying to connect VPN but not possible.", "vpn", "KB-003"),
    EvalQuestion(59, "arabic_influenced_english", "Please, I need solution for this issue urgently.", "ambiguous", None),
    EvalQuestion(60, "arabic_influenced_english", "My computer is not accepting the password.", "login_auth", None),
    EvalQuestion(61, "arabic_influenced_english", "The Teams is not opening with me.", "teams", None),
    EvalQuestion(62, "arabic_influenced_english", "I have issue in the network connection.", "wifi_network", "KB-101"),
    EvalQuestion(63, "arabic_influenced_english", "Before it was working good, now not working.", "ambiguous", None),
    EvalQuestion(64, "arabic_influenced_english", "I make restart but same problem.", "ambiguous", None),
    EvalQuestion(65, "arabic_influenced_english", "Please make ticket for IT department.", "ticket_request", None),
    EvalQuestion(66, "arabic_influenced_english", "I need IT support because my system is not working.", "ambiguous", None),
    EvalQuestion(67, "arabic_influenced_english", "There is problem when I open the application.", "ambiguous", None),
    EvalQuestion(68, "arabic_influenced_english", "My laptop is hanging too much.", "laptop_slow", "KB-001"),
    EvalQuestion(69, "arabic_influenced_english", "Kindly arrange technician to check my computer.", "ticket_request", None),
    EvalQuestion(70, "arabic_influenced_english", "I cannot do my work because of this problem.", "ambiguous", None),
]
