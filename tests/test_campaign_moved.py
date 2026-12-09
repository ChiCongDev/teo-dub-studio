"""03/12/2026: campaign folders moved to another drive, a same-name junction left in campaigns/. Synthetic data only."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from teodub.common import atomic_json, hash_file
from teodub.campaign_moved import campaign_place, same_place
from teodub.campaign_posting import campaign_posting_statuses
from teodub.campaign_settings import effective_job
from teodub.page_schedule import campaign_video_source
from teodub.page_schedule_add_ui import campaign_choices
from teodub.page_schedule_likes import campaign_likes

CAMPAIGN = 'a'*32
REVISION = 'b'*32


def junction(link, target):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


@unittest.skipUnless(sys.platform == 'win32', 'Windows junctions')
class MovedCampaignTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = self.root/'data'
        self.folder = self.data/'campaigns'/CAMPAIGN
        output_dir = self.root/'outputs'
        output_dir.mkdir(parents=True)
        self.output = output_dir/'Video 1.mp4'
        self.output.write_bytes(b'synthetic video')
        outputs = dict(video=str(self.output))
        job = self.folder/'jobs'/'0001'
        revision = job/'revisions'/REVISION
        atomic_json(job/'config.json', dict(directory=str(job)))
        atomic_json(revision/'config.json', dict(directory=str(revision)))
        atomic_json(revision/'state.json', dict(rendered=dict(outputs=outputs, hashes=dict(video=hash_file(self.output)))))
        atomic_json(self.folder/'campaign.json', dict(id=CAMPAIGN, name='Synthetic', output_dir=str(output_dir),
            items=[dict(number=1, status='completed', job=str(job), outputs=outputs, likes=7,
                        execution_job=str(revision), execution_config_sha256=hash_file(revision/'config.json'))]))

    def move(self, name=CAMPAIGN):
        """What the owner did: move the folder to another place and leave a junction with the same name."""
        target = self.root/'other drive'/name
        target.parent.mkdir()
        shutil.move(str(self.folder), str(target))
        junction(self.folder, target)
        self.addCleanup(lambda: self.folder.rmdir() if self.folder.is_junction() else None)
        return target

    def item(self):
        return json.loads((self.folder/'campaign.json').read_text(encoding='utf-8'))['items'][0]

    def test_schedule_saved_before_the_move_still_matches_after_it(self):
        before = campaign_video_source(self.data, self.folder, 1)
        target = self.move()
        after = campaign_video_source(self.data, self.folder, 1)
        self.assertEqual(after, before)
        self.assertEqual(after['campaign'], str(self.folder))
        self.assertEqual(campaign_place(self.data, self.folder), (self.folder, target))

    def test_job_and_revision_are_read_from_the_new_place(self):
        target = self.move()
        self.assertEqual(effective_job(self.folder, self.item()), target/'jobs'/'0001'/'revisions'/REVISION)
        self.assertEqual(effective_job(target, self.item()), target/'jobs'/'0001'/'revisions'/REVISION)

    def test_link_to_a_folder_of_another_name_or_the_new_place_itself_is_refused(self):
        target = self.move(name='c'*32)
        with self.assertRaises(ValueError):
            campaign_video_source(self.data, self.folder, 1)
        with self.assertRaises(ValueError):
            campaign_video_source(self.data, target, 1)

    def test_not_moved_campaign_is_unchanged(self):
        self.assertEqual(campaign_place(self.data, self.folder), (self.folder, self.folder))
        self.assertEqual(effective_job(self.folder, self.item()), self.folder/'jobs'/'0001'/'revisions'/REVISION)
        with self.assertRaises(ValueError):
            campaign_place(self.data, self.root/'outputs')
        self.assertFalse(same_place(self.root/'outputs', self.folder))

    def test_add_dialog_likes_and_campaign_tab_see_the_moved_campaign(self):
        source = campaign_video_source(self.data, self.folder, 1)
        self.move()
        self.assertEqual([row['name'] for row in campaign_choices(self.data)], ['Synthetic'])
        self.assertEqual(campaign_likes(self.data, source, {}), 7)
        manifest = json.loads((self.folder/'campaign.json').read_text(encoding='utf-8'))
        statuses = campaign_posting_statuses(self.data, self.folder, manifest)
        self.assertNotIn('định danh', json.dumps(statuses, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()
