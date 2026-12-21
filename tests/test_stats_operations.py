import datetime as dt
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from teodub.stats_operations import collect, enrich, reason
from teodub.page_schedule import PageScheduleStore
from teodub.stats_share import posts_today, counts_of

class Reporting(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = PageScheduleStore(self.root)
        self.folder = self.store.path.parent
        self.day = dt.date(2026,1,1)
        self.zero = dt.datetime.combine(self.day,dt.time()).timestamp()

    def add(self,delta,state,n):
        with self.store.database() as db:
            db.execute('INSERT INTO schedules (id,account_id,page_key,post_id,source_key,source,body,snapshot,due_at,created_at,state,message) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (str(n),'a','p',str(n),'c:'+str(n),json.dumps({'number':n,'path':'SECRET'}),'SECRET','{}',
                 self.zero+delta,'',state,'đăng nhập SECRET'))

    def hashes(self):
        return {p:hashlib.sha256(p.read_bytes()).digest() for p in self.root.rglob('*') if p.is_file()}

    def test_window_privacy_readonly(self):
        for i,(delta,state) in enumerate([(-60*86400,'published'),(-59*86400,'published'),(-1,'armed'),
                (0,'needs_attention'),(1,'paused'),(2,'scheduled'),(86399,'submitted'),(86400,'armed'),(172800,'armed')],1):
            self.add(delta,state,i)
        before=self.hashes()
        groups,_=collect(self.root,self.day)
        self.assertEqual(before,self.hashes())
        self.assertEqual(groups['a','p'],[[-59,0,0,2,0],[-1,1439,2,3,0],[0,0,1,4,1],[0,1439,0,7,0],[1,0,2,8,0]])
        self.assertEqual(counts_of(posts_today(self.root,self.day)['a','p']),[1,1,0])
        snapshot={'trang':[{}]}
        enrich(snapshot,[('a','p')],self.root,self.day,900000)
        self.assertNotIn('SECRET',json.dumps(snapshot))
        self.assertEqual(snapshot['trang'][0]['ops']['events'],groups['a','p'])

    def test_stock(self):
        self.add(0,'armed',1)
        for name,query,values in [
          ('ai-planning','CREATE TABLE policies(account_id,page_key,config)',('a','p','{"campaigns":["c"]}')),
          ('content-plans','CREATE TABLE plans(account_id,page_key,document)',('a','p','{"items":[{"video_key":"c:2"}]}'))]:
            with sqlite3.connect(self.folder/(name+'.sqlite3')) as db:
                db.execute(query)
                db.execute('INSERT INTO '+query.split()[2].split('(')[0]+' VALUES(?,?,?)',values)
            db.close()
        path=self.root/'campaigns'/'c'
        path.mkdir(parents=True)
        movie=path/'test.mp4'
        movie.write_bytes(b'test')
        items=[dict(number=i,status='completed',outputs={'video':str(movie)},no_post=i==4) for i in range(1,5)]
        (path/'campaign.json').write_text(json.dumps(dict(id='c',items=items,output_dir=str(path))))
        before=self.hashes()
        self.assertEqual(collect(self.root,self.day)[1],{('a','p'):1})
        self.assertEqual(before,self.hashes())

    def test_size_and_missing(self):
        before=self.hashes()
        snap={'trang':[{},{}]}
        enrich(snap,[('a','p'),('b','q')],self.root,self.day,45)
        self.assertEqual(snap,{'trang':[{},{}]})
        self.assertEqual(before,self.hashes())
        self.assertEqual(reason(None,'unknown SECRET'),0)
        self.assertEqual(reason(None,'Timeout'),4)

    def test_status_override(self):
        from teodub.page_schedule_recovery import STOPPED_BEFORE_PUBLISH
        self.add(0,'paused',1)
        with patch('teodub.page_schedule_recovery.attempt_label',return_value=STOPPED_BEFORE_PUBLISH):
            self.assertEqual(collect(self.root,self.day)[0]['a','p'],[[0,0,1,1,2]])

    def test_race_does_not_overwrite_original_numbers(self):
        self.add(1,'armed',1)
        snapshot={'trang':[{'dh':{'n':[0,0,0]}}]}
        enrich(snapshot,[('a','p')],self.root,self.day,900000)
        self.assertEqual(snapshot,{'trang':[{'dh':{'n':[0,0,0]}}]})

    def test_complete_sender_and_read_failure(self):
        from teodub.facebook_accounts import FacebookAccounts
        from teodub.stats_share import build_snapshot
        accounts=FacebookAccounts(self.root)
        key=accounts.add_account('F1')['id']
        page=accounts.save_page(key,'Test Page','facebook.com/profile.php?id=100','100')['id']
        self.add(60,'needs_attention',9)
        with self.store.database() as db:
            db.execute('UPDATE schedules SET account_id=?,page_key=?',(key,page))
        def build():
            return build_snapshot(self.root,now=dt.datetime.combine(self.day,dt.time()),version='1.0.21',computer='Test')
        before=self.hashes()
        result=build()
        self.assertEqual(result['trang'][0].pop('ops'),{'events':[[0,1,1,9,1]]})
        with patch('teodub.stats_operations.collect',side_effect=OSError('locked')):
            self.assertEqual(build(),result)
        self.assertEqual(before,self.hashes())

    def test_many_events(self):
        with self.store.database() as db:
            db.executemany('INSERT INTO schedules (id,account_id,page_key,post_id,source_key,source,body,snapshot,due_at,created_at,state,message) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                [(str(n),'a','p',str(n),'c:'+str(n),'{}','SECRET','{}',self.zero-n*3600,'','published','') for n in range(1000)])
        before=self.hashes()
        self.assertEqual(len(collect(self.root,self.day)[0]['a','p']),1000)
        self.assertEqual(before,self.hashes())
