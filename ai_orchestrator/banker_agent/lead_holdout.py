"""Separately authored fictional examples for a one-time offline title evaluation.

Each excerpt stands alone. A positive label is the complete designation printed
for the named individual at the recorded organization. A directory heading can
support such a lead but does not establish current employment. An empty label
means that the excerpt cannot uniquely support the complete designation.
"""

# All people, organizations and statements below are invented. There are no real
# profile URLs. Wording and expected titles are fixed before any scoring.
_EXAMPLES = (
    (
        "Dawnweave Capital",
        (
            ("Riva Nelkarin", "{n} — Vice President at {f} | Mumbai", "Vice President"),
            (
                "Ishan Vejsar",
                "{n} Roy — Managing Director at {f}. More results for {n}.",
                "",
            ),
            (
                "Kavya Sarmeli",
                "{n} • Director, Investment Banking • {f}",
                "Director, Investment Banking",
            ),
            ("Anay Tulsavir", "From 2017 to 2021, {n} was a Partner at {f}.", ""),
            (
                "Rina Madgaleh",
                "{n} - Senior Analyst at {f} Insurance Brokers | Compare with {f} staff",
                "",
            ),
            (
                "Arunesh Naveli",
                "Team at {f}: {n} (Executive Director). View biography",
                "Executive Director",
            ),
        ),
    ),
    (
        "Marblewing Securities",
        (
            ("Tanvi Roonal", "{n} | Equity Research | {f} | Pune", ""),
            (
                "Jeevan Sorvath",
                "{n} works for {f} as a Senior Associate.",
                "Senior Associate",
            ),
            (
                "Aditi Ramvyas",
                "{n} has interests in finance. People with similar names: Aditi Ramvyas K. — Analyst at {f}",
                "",
            ),
            (
                "Sonia Madvair",
                "Professional directory: {n}, CFA — Assistant Vice President at {f}",
                "Assistant Vice President",
            ),
            (
                "Tavish Vandele",
                "{n} - analyst at Bramblepact Markets. Clients: {f}, Orangeblink Wealth",
                "",
            ),
            (
                "Rupali Torish",
                "{n} — Assistant to the Managing Director, {f}. Administrative team.",
                "Assistant to the Managing Director",
            ),
        ),
    ),
    (
        "Aspenlace Advisory",
        (
            (
                "Aarvi Rajenar",
                "Contact {n} | Partner at {f} | Team directory",
                "Partner",
            ),
            (
                "Nilesh Sateran",
                "{n}, Founder of Lanternmoss Studios, talks to a Partner at {f} about fundraising.",
                "",
            ),
            (
                "Gauri Priyavik",
                "{n} | {f} | Position: Principal | Office: Delhi",
                "Principal",
            ),
            (
                "Tapan Chivani",
                "{n} - Investment Banking Analyst - {f} | Professional profile",
                "Investment Banking Analyst",
            ),
            (
                "Kreeti Valora",
                "{n} — Associate Director at {f} until last quarter. Now independent.",
                "",
            ),
            (
                "Rohan Jorvali",
                "Leadership roster: {n}, {f} • Milind Sarnoor, Managing Director, {f}",
                "",
            ),
        ),
    ),
    (
        "Irisquay Investment Bank",
        (
            (
                "Mona Kelvish",
                "{n}: Senior Vice President at {f} • Earlier assignments in operations.",
                "Senior Vice President",
            ),
            (
                "Kiran Venrose",
                "{n} has applied for the open Director position at {f}.",
                "",
            ),
            (
                "Tejal Marvik",
                "{n} — Principal at {f} or Partner at the same bank? Two profiles found.",
                "",
            ),
            ("Zubin Merivale", "{n} | Senior Vice Presi… | {f}", ""),
            (
                "Trisha Alvank",
                "{n} is the Head of Corporate Finance at {f}.",
                "Head of Corporate Finance",
            ),
            (
                "Sujay Rindal",
                "{n} — Ex-Vice President at {f} | Independent consultant",
                "",
            ),
        ),
    ),
    (
        "Mosaicfen Partners",
        (
            (
                "Ritesh Soldevi",
                "{n} | Job alerts: Analyst at {f} • 7 positions available",
                "",
            ),
            (
                "Devika Jasray",
                "{n} — Partner and Head of Investment Banking at {f}",
                "Partner and Head of Investment Banking",
            ),
            (
                "Priya Vandelor",
                "{n} - Managing Director at {f} | Social profile",
                "Managing Director",
            ),
            (
                "Mihir Polvane",
                "Advisory board | {f} | {n}, former Executive Director of Bramblepact Markets",
                "",
            ),
            ("Ragini Mourvel", "{n} | Currently a VP with {f}. Based in Mumbai.", "VP"),
            (
                "Uday Venvari",
                "{n} — Partner at Mosaicfen Bank | Followed companies: {f}",
                "",
            ),
        ),
    ),
    (
        "Cedarthimble Ventures",
        (
            (
                "Saumya Navrid",
                "{n}, an Associate at {f}, focuses on early stage companies.",
                "Associate",
            ),
            (
                "Ila Dhanveth",
                "{n} and Soni Kesvash joined {f}. One is a Director and the other an Associate.",
                "",
            ),
            (
                "Neil Malrovi",
                "{n} — Director at Copperstead Labs. {f} is an investor in the company.",
                "",
            ),
            (
                "Manasi Kothrel",
                "{n} | {f} internship programme | Mentor: Director Avik Desvol",
                "",
            ),
            (
                "Joydeep Sarvial",
                "{n} - Managing Partner - {f} | Bengaluru, India",
                "Managing Partner",
            ),
            (
                "Ayaan Rohithal",
                "Profile of {n} at {f}. Recommended profiles: Aman Rohithal — Investment Analyst at {f}",
                "",
            ),
        ),
    ),
    (
        "Baylinen Capital Advisors",
        (
            (
                "Shreya Domvel",
                "{n} – Executive Vice President, Capital Markets at {f}",
                "Executive Vice President, Capital Markets",
            ),
            (
                "Ravi Venora",
                "{n} - Senior Analyst | Former company: {f}. Current employer undisclosed.",
                "",
            ),
            (
                "Divya Amveth",
                "{n} - Associate Director at {f} | View professional history",
                "Associate Director",
            ),
            (
                "Pallav Kornek",
                "{n}, Director at {f} (2014–2020), now works with an angel syndicate.",
                "",
            ),
            (
                "Meera Kondavi",
                "Board announcement: {n} will become Chair of {f} next year.",
                "",
            ),
            (
                "Arnav Rojane",
                "{n}, Managing Director & CEO, {f}",
                "Managing Director & CEO",
            ),
        ),
    ),
    (
        "Junipercoil Corporate Finance",
        (
            ("Nisha Sorelik", "{n} | MBA, Finance | {f} • Volunteer network", ""),
            ("Omkar Sepnath", "{n} is a Senior Manager at {f}.", "Senior Manager"),
            (
                "Vrinda Selvora",
                "{n} — Vice President at {f}? Find out who held the position in 2015.",
                "",
            ),
            (
                "Rahil Torneya",
                "Two accounts named {n}: Director at {f} / Analyst at {f}.",
                "",
            ),
            (
                "Shalini Goralv",
                "Corporate directory: {n} | {f} | Designation: Chief Financial Officer",
                "Chief Financial Officer",
            ),
            (
                "Nikhil Shelvani",
                "{n}, a reporter, spoke with the Vice President at {f}.",
                "",
            ),
        ),
    ),
    (
        "Plumharp Asset Management",
        (
            (
                "Mira Nivolin",
                "{n} - Portfolio Manager at {f} | Funds and commentary",
                "Portfolio Manager",
            ),
            (
                "Amit Varkule",
                "{n} — Sales Manager at Plumharp Asset Managers. Results also include {f}.",
                "",
            ),
            (
                "Asha Varneth",
                "{n} joined {f} from Copperstead Capital, where she was a Partner.",
                "",
            ),
            (
                "Harish Somvian",
                "Investment team | {n} — Chief Investment Officer, {f}",
                "Chief Investment Officer",
            ),
            (
                "Tina Norvale",
                "{n}: previously an Analyst with {f}, now a graduate student.",
                "",
            ),
            ("Nishant Surdevan", "{n} - AVP at {f} | Employer directory", "AVP"),
        ),
    ),
    (
        "Wattlecrest Financial Services",
        (
            (
                "Supriya Nahvel",
                "{n} — Vice President at an undisclosed lender | Education: {f} Academy",
                "",
            ),
            (
                "Anil Mishveth",
                "{n} – Associate Vice President at {f} | Mumbai Area",
                "Associate Vice President",
            ),
            (
                "Tara Kulven",
                "{n} | Banking | {f} • Senior leadership programme participant",
                "",
            ),
            (
                "Rehan Sadorel",
                "{n} - VP, Transaction Advisory - {f}",
                "VP, Transaction Advisory",
            ),
            (
                "Jaya Dewrin",
                "{n} — Director at Wattlecrest Financial… | Related: {f}",
                "",
            ),
            (
                "Rajat Shivron",
                "Successor sought after {n} resigned as Managing Director at {f}.",
                "",
            ),
        ),
    ),
    (
        "Ivorybrook Equity Research",
        (
            (
                "Kunal Velsora",
                "{n} — Research Analyst at {f}. Covers consumer companies.",
                "Research Analyst",
            ),
            (
                "Mitali Solvani",
                "{n}, an analyst at Glasshollow Media, prepared a report on {f}.",
                "",
            ),
            (
                "Reema Vareli",
                "{n} - Vice President - {f} | Analyst profile",
                "Vice President",
            ),
            (
                "Armaan Kethar",
                "{n}, Director at {f}, left in March to start a new firm.",
                "",
            ),
            (
                "Payal Arvent",
                "{n} | Associate at {f} | Joined the team in 2021",
                "Associate",
            ),
            (
                "Vaibhav Tejlok",
                "{f} award ceremony: {n} presented an award to Senior Analyst Tanay Rishvel.",
                "",
            ),
        ),
    ),
    (
        "Opaltide Advisors",
        (
            ("Juhi Narevar", "{n} is seeking a role as an Analyst at {f}.", ""),
            (
                "Ishita Karvane",
                "Leadership | {f} | {n} • Founding Partner",
                "Founding Partner",
            ),
            (
                "Pritam Naverli",
                "{n} — Managing Director at Opaltide Advisors Europe | See also {f} in India",
                "",
            ),
            (
                "Namrata Senver",
                "{n} — Former Partner at {f}. Past assignments in Asia.",
                "",
            ),
            (
                "Sameer Kashvol",
                "{n}, Director, Mergers & Acquisitions at {f} | Mumbai",
                "Director, Mergers & Acquisitions",
            ),
            (
                "Anjali Perwaniq",
                "{n} at {f} • Experience: 10 years • Head office: Bengaluru",
                "",
            ),
        ),
    ),
)


def cases():
    """Yield contact, exact excerpt, and expected title without invoking application code."""
    for group, (firm, entries) in enumerate(_EXAMPLES, 1):
        for position, (name, template, title) in enumerate(entries, 1):
            contact = {
                "id": f"fictional-{group:02}-{position:02}",
                "name": name,
                "firm": firm,
            }
            yield contact, template.format(n=name, f=firm), title
