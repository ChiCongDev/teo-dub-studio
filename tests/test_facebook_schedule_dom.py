"""Owner request, 26/11/2026: "Hẹn giờ đăng trên Facebook" in a real, offline Chrome page that copies Facebook's scheduling panel.

The panel copies what was seen live on 26/11 (work/20261126-fb-schedule-probe):
- the "Lựa chọn lịch đăng" button shows its current choice;
- the radios PUBLISH_NOW / SCHEDULE_FOR_LATER;
- a Date combobox that ignores typing and opens a calendar of gridcells with "Next Month";
- a Time combobox with a list of 5-minute options;
- "Xong", after which the final button reads "Lên lịch".

What these tests check:
- The chosen date and time are read back.
- "Lên lịch" is clicked exactly once.
- A time Facebook does not offer, or a composer Facebook keeps open, stops without a second click.
- A usual post on the same screen is unchanged.
No user profile, no network, no Facebook."""
from datetime import date, datetime, time as clock, timedelta
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from teodub import facebook_web_post
from tests import test_page_browser_dom as fixture

SETTINGS = '''<section id="settings" role="dialog" aria-label="Tạo bài viết" hidden>
      <h2>Cài đặt thước phim</h2><div id="caption" role="textbox" contenteditable="true" style="white-space:pre-wrap" aria-label="Mô tả thước phim của bạn..."></div>
      <div id="finalPreview"></div><button onclick="publish()">Đăng</button></section>'''

PANEL = '''<section id="settings" role="dialog" aria-label="Tạo bài viết" hidden>
      <div id="main"><h2>Cài đặt thước phim</h2><div id="caption" role="textbox" contenteditable="true" style="white-space:pre-wrap" aria-label="Mô tả thước phim của bạn..."></div>
      <div id="finalPreview"></div>
      <div role="button" tabindex="0" id="opts" onclick="openPanel()"><div>Lựa chọn lịch đăng</div> <div id="optsLine">Đăng ngay</div></div>
      <button id="final" onclick="finalClick()">Đăng</button></div>
      <div id="panel" hidden><h2>Lựa chọn lịch đăng</h2>
        <label><input type="radio" name="when" value="PUBLISH_NOW" checked onchange="pick()">Đăng ngay</label>
        <label><input type="radio" name="when" value="SCHEDULE_FOR_LATER" onchange="pick()">Lên lịch đăng sau</label>
        <div id="fields" hidden><input id="dateField" role="combobox" type="text" aria-expanded="false" readonly onclick="openCalendar()">
          <input id="timeField" role="combobox" type="text" aria-haspopup="listbox" readonly onclick="openTimes()"></div>
        <div id="calendar" hidden><button aria-label="Next Month" onclick="shiftMonth(1)">›</button><div role="grid" id="grid"></div></div>
        <div role="listbox" id="times" aria-label="Time" hidden style="max-height:120px;overflow:auto"></div>
        <button onclick="done()">Xong</button></div></section>'''

SCRIPT = '''<script>
  const MONTHS=['January','February','March','April','May','June','July','August','September','October','November','December'];
  const DAYS=['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];
  const today=new Date();today.setHours(0,0,0,0);const lastDay=new Date(today.getTime()+29*86400000);
  let chosen=new Date(Date.now()+2*3600000);chosen.setMinutes(Math.floor(chosen.getMinutes()/5)*5,0,0);
  let view=new Date(chosen.getFullYear(),chosen.getMonth(),1);
  const later=()=>document.querySelector('input[value=SCHEDULE_FOR_LATER]').checked;
  function fmtDate(d){return MONTHS[d.getMonth()].slice(0,3)+' '+d.getDate()+', '+d.getFullYear();}
  function fmtTime(h,m){return (h%12||12)+':'+String(m).padStart(2,'0')+'\\u202f'+(h<12?'AM':'PM');}
  function sync(){dateField.value=fmtDate(chosen);timeField.value=fmtTime(chosen.getHours(),chosen.getMinutes());}
  function openPanel(){window.optsClicks=(window.optsClicks||0)+1;main.hidden=true;panel.hidden=false;sync();pick();}
  function pick(){fields.hidden=!later();}
  function openCalendar(){calendar.hidden=false;times.hidden=true;view=new Date(chosen.getFullYear(),chosen.getMonth(),1);draw();}
  function shiftMonth(n){window.monthShifts=(window.monthShifts||0)+1;view=new Date(view.getFullYear(),view.getMonth()+n,1);draw();}
  function draw(){grid.innerHTML='';const n=new Date(view.getFullYear(),view.getMonth()+1,0).getDate();
    for(let i=1;i<=n;i++){const d=new Date(view.getFullYear(),view.getMonth(),i);const c=document.createElement('div');
      c.setAttribute('role','gridcell');c.textContent=DAYS[d.getDay()]+', '+MONTHS[d.getMonth()]+' '+i+', '+d.getFullYear();
      if(d<today||d>lastDay)c.setAttribute('aria-disabled','true');
      c.onclick=()=>{if(c.getAttribute('aria-disabled')==='true')return;
        chosen=new Date(d.getFullYear(),d.getMonth(),d.getDate(),chosen.getHours(),chosen.getMinutes());calendar.hidden=true;sync();};
      grid.append(c);}}
  function openTimes(){times.hidden=false;calendar.hidden=true;times.innerHTML='';
    for(let m=0;m<1440;m+=5){if(window.skipTime===m)continue;const o=document.createElement('div');o.setAttribute('role','option');
      o.textContent=fmtTime(Math.floor(m/60),m%60);o.onclick=()=>{chosen.setHours(Math.floor(m/60),m%60,0,0);times.hidden=true;sync();};
      times.append(o);}}
  function done(){if(later()){optsLine.textContent=fmtDate(chosen)+' at '+fmtTime(chosen.getHours(),chosen.getMinutes());
      final.textContent='Lên lịch';}else{optsLine.textContent='Đăng ngay';final.textContent='Đăng';}
    panel.hidden=true;main.hidden=false;}
  function finalClick(){if(final.textContent==='Lên lịch'){window.scheduled=(window.scheduled||[]).concat([dateField.value+' '+timeField.value]);
      if(!window.stayOpen)settings.hidden=true;}else{publish();}}
  window.skipTime=SKIP;window.stayOpen=STAY;
</script>'''


def schedule_fixture(*, skip=None, stay=False):
    page = fixture.reel_fixture()
    assert page.count(SETTINGS) == 1
    return (page.replace(SETTINGS, PANEL)+SCRIPT.replace('SKIP', 'null' if skip is None else str(skip))
            .replace('STAY', 'true' if stay else 'false'))


def local(day, hour, minute):
    return datetime.combine(day, clock(hour, minute)).timestamp()


class FacebookScheduleDomTests(unittest.TestCase):
    setUpClass = fixture.BrowserDomTests.__dict__['setUpClass']
    tearDownClass = fixture.BrowserDomTests.__dict__['tearDownClass']

    def setUp(self):
        fixture.BrowserDomTests.setUp(self)
        self.enterContext(patch.object(facebook_web_post, 'SCHEDULE_SETTLE_SECONDS', 1))

    draft = fixture.BrowserDomTests.draft
    publish = fixture.BrowserDomTests.publish
    saved = fixture.BrowserDomTests.saved
    composer_tab = fixture.BrowserDomTests.composer_tab

    def reel(self, **options):
        self.html = schedule_fixture(**options)
        path = Path(self.temp.name)/'reel.mp4'
        path.write_bytes(b'Local fixture video only')
        return self.draft(body='Đã duyệt lời #CauCa', paths=[path])

    def prepare(self, post, schedule_at=None):
        return self.publisher.prepare(self.context, self.account['id'], self.target['id'], post['id'], progress=self.progress.append,
                                      schedule_at=schedule_at)

    def test_the_date_and_time_are_chosen_read_back_and_scheduled_with_one_click(self):
        at = local(date.today()+timedelta(days=1), 11, 0)
        post = self.reel()
        prepared = self.prepare(post, at)
        tab = self.composer_tab()
        review = prepared['browser_review']
        self.assertEqual(prepared['state'], 'review')
        self.assertEqual(review['scheduled_for'], at)
        self.assertIn('11:00', review['composer']['schedule_summary'].replace(' ', ' '))
        self.assertEqual(tab.evaluate('final.textContent'), 'Lên lịch')
        self.assertIsNone(tab.evaluate('window.scheduled'))  # Nothing scheduled yet …
        result = self.publish(post)
        self.assertTrue(result['verification_paused'])
        shown = datetime.fromtimestamp(at)
        self.assertEqual(tab.evaluate('window.scheduled'),  # … then exactly once, at that date and time.
                         [f'{shown:%b} {shown.day}, {shown.year} 11:00 AM'])
        self.assertIsNone(tab.evaluate('window.posts'))  # Never "Đăng ngay".
        saved = self.saved(post)
        self.assertEqual(saved['state'], 'unknown')
        self.assertIn('Đã bấm Lên lịch trên Facebook', saved['message'])
        self.assertNotIn('Trên Chrome còn hiện', saved['message'])
        with self.assertRaises(ValueError):
            self.publish(post)
        self.assertEqual(len(tab.evaluate('window.scheduled')), 1)

    def test_a_later_month_is_reached_with_next_month(self):
        day = date.today()+timedelta(days=27)
        at = local(day, 17, 20)
        post = self.reel()
        self.prepare(post, at)
        tab = self.composer_tab()
        start = datetime.fromtimestamp(time.time()+2*3600)
        self.assertEqual(tab.evaluate('window.monthShifts') or 0, (day.year-start.year)*12+day.month-start.month)
        self.publish(post)
        self.assertEqual(tab.evaluate('window.scheduled'), [f'{day:%b} {day.day}, {day.year} 5:20 PM'])

    def test_a_time_facebook_does_not_offer_stops_before_the_final_click(self):
        at = local(date.today()+timedelta(days=1), 11, 0)
        post = self.reel(skip=11*60)
        with self.assertRaisesRegex(ValueError, 'không có giờ 11:00'):
            self.prepare(post, at)
        tab = self.composer_tab()
        self.assertIsNone(tab.evaluate('window.scheduled'))
        self.assertIsNone(tab.evaluate('window.posts'))
        self.assertEqual(self.saved(post)['state'], 'unknown')  # The upload happened: checked by hand, never retried.

    def test_times_facebook_cannot_take_are_refused_before_anything_is_touched(self):
        for at, reason in ((local(date.today()+timedelta(days=1), 11, 3), 'tròn 5 phút'),
                           (time.time()+600, 'ít nhất 30 phút'), (time.time()+40*86400, 'không quá 28 ngày')):
            with self.subTest(reason=reason):
                post = self.reel()
                with self.assertRaisesRegex(ValueError, reason):
                    self.prepare(post, at)
                if reason != 'tròn 5 phút':
                    self.assertEqual(self.saved(post)['state'], 'draft')

    def test_a_composer_facebook_keeps_open_is_reported_after_one_click(self):
        at = local(date.today()+timedelta(days=1), 11, 0)
        post = self.reel(stay=True)
        self.prepare(post, at)
        tab = self.composer_tab()
        with patch.object(facebook_web_post, 'SCHEDULE_ACCEPT_SECONDS', 1):
            with self.assertRaisesRegex(ValueError, 'vẫn mở'):
                self.publish(post)
        self.assertEqual(len(tab.evaluate('window.scheduled')), 1)
        self.assertEqual(self.saved(post)['state'], 'unknown')

    def test_08_12_a_composer_that_comes_back_is_not_taken_as_scheduled(self):
        at = local(date.today()+timedelta(days=1), 11, 0)
        post = self.reel()
        self.prepare(post, at)
        tab = self.composer_tab()
        # The screen goes away at the click (as on 07/12) and comes back with Facebook's refusal.
        tab.evaluate("final.addEventListener('click', () => setTimeout(() => { settings.hidden = false; }, 700))")
        with patch.object(facebook_web_post, 'SCHEDULE_ACCEPT_SECONDS', 3), patch.object(facebook_web_post, 'SCHEDULE_SETTLE_SECONDS', 2):
            with self.assertRaisesRegex(ValueError, 'vẫn mở'):
                self.publish(post)
        self.assertEqual(len(tab.evaluate('window.scheduled')), 1)

    def test_08_12_what_facebook_still_shows_is_kept_with_the_post(self):
        at = local(date.today()+timedelta(days=1), 11, 0)
        post = self.reel()
        self.prepare(post, at)
        tab = self.composer_tab()
        tab.evaluate("""final.addEventListener('click', () => setTimeout(() => { const d = document.createElement('div');
            d.setAttribute('role', 'alert'); d.textContent = 'Không thể lên lịch bài này'; document.body.append(d); }, 100))""")
        self.assertTrue(self.publish(post)['verification_paused'])
        self.assertIn('«Không thể lên lịch bài này»', self.saved(post)['message'])
        self.assertEqual(len(tab.evaluate('window.scheduled')), 1)

    def cover(self, seconds):
        """Something of Facebook over "Lựa chọn lịch đăng" for `seconds` from the moment the settings screen opens."""
        self.html += ("""<script>(()=>{let put=false;setInterval(()=>{if(put||settings.hidden||!opts.getClientRects().length)return;put=true;
            const r=opts.getBoundingClientRect(),d=document.createElement('div');d.textContent='Thông báo mới của Facebook';
            d.style.cssText=`position:fixed;z-index:99999;background:#fff;left:${r.left-20}px;top:${r.top-20}px;width:${r.width+40}px;`
              +`height:${r.height+40}px`;document.body.append(d);setTimeout(()=>d.remove(),%d);},50);})()</script>""" % (seconds*1000))

    def test_08_12_a_button_covered_for_a_while_is_waited_for(self):
        at = local(date.today()+timedelta(days=1), 11, 0)
        post = self.reel()
        self.cover(14)  # Longer than the 10 seconds that stopped Video 75.
        self.assertEqual(self.prepare(post, at)['browser_review']['scheduled_for'], at)

    def test_08_12_a_button_covered_too_long_stops_before_any_click_and_says_what_covers_it(self):
        at = local(date.today()+timedelta(days=1), 11, 0)
        post = self.reel()
        self.cover(120)
        with patch.object(facebook_web_post, 'PUBLISH_COVER_WAIT_SECONDS', 3), self.assertRaisesRegex(ValueError, 'bị một ô của Facebook che'):
            self.prepare(post, at)
        tab = self.composer_tab()
        self.assertIsNone(tab.evaluate('window.optsClicks'))
        self.assertIsNone(tab.evaluate('window.scheduled'))

    def test_a_usual_post_on_the_same_screen_is_unchanged(self):
        post = self.reel()
        prepared = self.prepare(post)
        tab = self.composer_tab()
        self.assertNotIn('scheduled_for', prepared['browser_review'])
        self.assertIsNone(tab.evaluate('window.optsClicks'))
        self.assertEqual(self.publish(post)['state'], 'published')
        self.assertEqual(tab.evaluate('window.posts'), 1)
        self.assertIsNone(tab.evaluate('window.scheduled'))
