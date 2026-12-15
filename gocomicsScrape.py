#!/usr/bin/env python3

import datetime
from html import unescape
from html.parser import HTMLParser
import re
import sys
import time
import urllib.request, urllib.parse, urllib.error
import xml.dom.minidom
import json
from xml.sax.saxutils import escape as xml_escape
from playwright.sync_api import sync_playwright

XHTML_NS = "http://www.w3.org/1999/xhtml"

# gocomics.com sits behind a WAF (BunnyCDN) that answers the default headless
# Chromium User-Agent ("HeadlessChrome/…") and bare urllib/requests calls with
# an "403 - Access Forbidden" page. A normal desktop Chrome User-Agent in a
# regular browsing context is served normally, so present that instead.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/135.0.0.0 Safari/537.36"
)

numberOfDaysToScrap = 7
SLEEP_BETWEEN_COMICS = 10
SLEEP_BETWEEN_RETRIES = 600
MAX_RETRIES = 0


def open_url(url):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            user_agent=BROWSER_USER_AGENT,
            locale="en-US",
        )
        page = context.new_page()
        page.goto(url)
        content = page.content() # This will contain the JS-rendered data
        context.close()
        browser.close()
        return content



def get_homepage_data(strip_id):
    class HomepageParser(HTMLParser):
        def __init__(self):
            HTMLParser.__init__(self)
            self.title = ""
            self.in_title = False
            self.in_script = False
            self.series = None

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "title":
                self.in_title = True
            if tag == "script" and attrs.get("type") == "application/ld+json":
                self.in_script = True

        def handle_endtag(self, tag):
            if tag == "title":
                self.in_title = False
            if tag == "script":
                self.in_script = False

        def handle_data(self, data):
            if self.in_title and not self.title:
                self.title += data
                self.title = re.sub(r"\s*\|.*$", "", self.title)
                match_obj = re.match("Read (.*) by .*", self.title)
                if match_obj:
                    self.title = match_obj.group(1)
            elif self.in_script:
                # The page <title> is now just "GoComics"; the comic name
                # lives in the ComicSeries ld+json block.
                try:
                    data = json.loads(data)
                except Exception:
                    return
                if isinstance(data, dict) and data.get("@type") == "ComicSeries":
                    self.series = data.get("name")

    homepage_url = "https://www.gocomics.com/%s" % strip_id
    homepage_file = open_url(homepage_url)
    parser = HomepageParser()
    parser.feed(homepage_file)
    parser.close()

    if parser.series:
        parser.title = parser.series

    if not parser.title:
        return None, []

    today = datetime.date.today()
    strips = []
    for i in range(0, numberOfDaysToScrap):
        strip_date = today - datetime.timedelta(days=i)
        strip_url = "%s/%s" % (homepage_url, strip_date.strftime("%Y/%m/%d"))
        strips.append((strip_date, strip_url))

    return parser.title, strips


def get_strip_image_url(strip_url):
    """Return the image URL of the strip on a dated GoComics page.

    The old site wrapped the strip in <section class="ShowComicViewer"> with an
    embedded ld+json ImageObject; the current site renders it directly as
    <img class="…comic__image…">, with the strip date in the alt text
    ("… for December 13, 2026"). Return that image, dropping the CDN image
    optimizer query so the original asset is used.
    """

    class ImageParser(HTMLParser):
        def __init__(self, expected_date):
            HTMLParser.__init__(self)
            self.expected_date = expected_date
            self.first_url = None
            self.dated_url = None

        def handle_starttag(self, tag, attrs):
            if tag.lower() != "img":
                return
            attrs = dict(attrs)
            if "comic__image" not in attrs.get("class", ""):
                return
            src = attrs.get("src")
            if not src:
                return
            src = unescape(src).split("?")[0]
            if self.first_url is None:
                self.first_url = src
            if self.expected_date and self.expected_date in attrs.get("alt", ""):
                self.dated_url = src

    expected_date = None
    match = re.search(r"/(\d{4})/(\d{2})/(\d{2})/?$", strip_url)
    if match:
        date = datetime.date(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        )
        expected_date = "for %s %d, %d" % (date.strftime("%B"), date.day, date.year)

    parser = ImageParser(expected_date)
    parser.feed(open_url(strip_url))
    parser.close()

    # The first comic__image on the page is the requested strip; use it when
    # the alt text no longer carries the date.
    return parser.dated_url or parser.first_url


def scrape(comic_id):

    title, strips = get_homepage_data(comic_id)

    xmlContent = []
    xmlContent.append('<?xml version="1.0" encoding="utf-8"?>')
    xmlContent.append('<feed xmlns="http://www.w3.org/2005/Atom">')
    xmlContent.append("<title>%s</title>" % xml_escape(title))

    strip_count = 0
    for strip_date, strip_url in strips:
        counter = 0
        # print time.localtime()
        strip_image_url = None
        while True:
            try:
                strip_image_url = get_strip_image_url(strip_url)
                break
            except:
                print(
                    "Retrying %s in %d" % (strip_url, SLEEP_BETWEEN_RETRIES),
                    file=sys.stderr,
                )
                counter = counter + 1
                if counter >= MAX_RETRIES:
                    break
                time.sleep(SLEEP_BETWEEN_RETRIES)
        if not strip_image_url:
            continue
        strip_count += 1
        print('     ',strip_date.isoformat())
        xmlContent.append("<entry>")
        xmlContent.append(
            "  <title>%s</title>" % xml_escape(strip_date.strftime("%A, %B %d, %Y"))
        )
        xmlContent.append("  <id>%s</id>" % strip_url)
        xmlContent.append(
            "  <published>%sT12:00:00.000Z</published>" % strip_date.isoformat()
        )
        xmlContent.append(
            '  <link rel="alternate" href="%s" type="text/html"/>'
            % xml_escape(strip_url)
        )
        xmlContent.append('  <content type="xhtml">')
        xmlContent.append(
            '    <div xmlns="%s"><img src="%s"/></div>'
            % (XHTML_NS, xml_escape(strip_image_url))
        )
        xmlContent.append("  </content>")
        xmlContent.append("</entry>")

        time.sleep(SLEEP_BETWEEN_COMICS)

    # if not strip_count:
    # xmlContent.append '<entry>'
    # xmlContent.append '  <title>Could not scrape feed</title>'
    # xmlContent.append '  <id>tag:persistent.info,2013:gocomics-scrape-%d</id>' % int(time.time())
    # xmlContent.append '  <link rel="alternate" href="https://github.com/mihaip/feed-scraping" type="text/html"/>'
    # xmlContent.append '  <content type="html">'
    # xmlContent.append '    Could not scrape the feed. Check the GitHub repository for updates.'
    # xmlContent.append '  </content>'
    # xmlContent.append '</entry>'

    xmlContent.append("</feed>")

    return "\n".join(xmlContent)
