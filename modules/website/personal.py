"""The public website holds pages and settings, not people's data. The editor who owns or locked a page is kept for accountability."""

DECLARATIONS = []

PAGE = "A public page. Its text is published content, not personal data; the editor who owns it or locked it is kept for accountability."
EXEMPT = {
    "website.HomePage": PAGE,
    "website.StandardPage": PAGE,
    "website.AdmissionIndexPage": PAGE,
    "website.AdmissionCyclePage": PAGE,
    "website.EventIndexPage": PAGE,
    "website.EventPage": PAGE,
    "website.JournalIndexPage": PAGE + " The submission email is the journal's own address.",
    "website.SiteSettings": "The department's own address and email addresses, not a person's.",
    "website.BrandSettings": "Logos, colours, fonts and home page pictures of the department. It points at no person; who changed it is in the audit log.",
    "website.PhotoStripItem": "A photo in the home page strip and the sentence describing it. A published picture, not a person's record.",
    "website.VideoClip": "A video (an uploaded file or a YouTube or Vimeo link), its title, poster and captions, shown on the public site. It points at no person; "
                         "the help text tells editors to publish pictures of people who have agreed; who changed it is in the audit log.",
    "website.GalleryItem": "A photo in the home page gallery with its alt text and caption. A published picture, not a person's record; editors are told to "
                           "publish pictures of people who have agreed.",
}
