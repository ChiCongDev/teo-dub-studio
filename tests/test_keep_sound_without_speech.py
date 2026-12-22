"""22/12/2026: a link may publish a video with no speech with its own sound (opt-in, default off)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from teodub import pipeline
from teodub.audio_mix import validate_keep_sound
from teodub.common import hash_file
from tests.test_render import source_video

STOP = 'Chưa nhận được lời nói trong video. Có thể cung cấp SRT Việt đã chuẩn bị.'


def config(base, source, **extra):
    job = base/'job'
    job.mkdir(exist_ok=True)
    return dict(voice_provider='local', voice='Ngọc Huyền', reading_style='conversation', voice_speed=1.0, speed=1.0,
                original_gain=.56, voice_gain=1.36, asr_model='auto', translation_model='gpt-6-luna', translation_effort='low',
                tts_model='v3turbo', burn_subtitles=True, subtitle_color='white', subtitle_weight='bold', subtitle_size=16,
                subtitle_box='white', mode='full', directory=str(job), stop_file=str(job/'stop.request'), input=str(source),
                subtitles=None, original_dir=str(base/'goc'), output_dir=str(base/'out'), campaign_basename='Video 1_22-12-2026', **extra)


class KeepSoundTests(unittest.TestCase):
    def test_validate(self):
        self.assertEqual(validate_keep_sound({}), dict(keep_sound_without_speech=False))
        self.assertEqual(validate_keep_sound({'keep_sound_without_speech': True}), dict(keep_sound_without_speech=True))
        for bad in ('yes', 1, None):
            with self.assertRaises(ValueError):
                validate_keep_sound({'keep_sound_without_speech': bad})

    def test_settings_stay_the_same_when_off(self):
        from teodub.campaign import CONFIG_KEYS
        from teodub.campaign_settings import validate_settings
        base = dict(voice_provider='local', voice='Ngọc Huyền', reading_style='conversation', voice_speed=1.0, speed=1.0)
        off, absent = validate_settings(dict(base, keep_sound_without_speech=False)), validate_settings(base)
        self.assertNotIn('keep_sound_without_speech', off)
        self.assertEqual(off, absent)
        self.assertIs(validate_settings(dict(base, keep_sound_without_speech=True))['keep_sound_without_speech'], True)
        self.assertIn('keep_sound_without_speech', CONFIG_KEYS)

    def test_change_is_seen(self):
        from teodub.campaign_config_ui import changed_parts
        self.assertEqual(changed_parts({}, {'keep_sound_without_speech': True}), ['video không lời'])
        self.assertEqual(changed_parts({}, {}), [])

    def run_job(self, **extra):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base/'in.mp4'
            source_video(source, audio=True, duration=2)
            cfg = config(base, source, **extra)
            with mock.patch('teodub.asr.transcribe', side_effect=ValueError(STOP)):
                first = pipeline.run(cfg)
                second = pipeline.run(cfg) if first['status'] == 'completed' else None
            state = json.loads((Path(cfg['directory'])/'state.json').read_text(encoding='utf-8')) if first['status'] == 'completed' else {}
            checked = None
            if first['status'] == 'completed':
                rendered = state['rendered']
                checked = all(hash_file(p) == rendered['hashes'][k] for k, p in rendered['outputs'].items())
            return first, second, checked

    def test_off_keeps_the_old_stop(self):
        first, _, _ = self.run_job()
        self.assertEqual(first['status'], 'failed')
        self.assertEqual(first['message'], STOP)

    def test_on_publishes_with_own_sound_and_checked_hashes(self):
        first, second, checked = self.run_job(keep_sound_without_speech=True)
        self.assertEqual(first['status'], 'completed')
        self.assertEqual(set(first['outputs']), {'video', 'plan', 'quality'})
        self.assertTrue(checked)
        self.assertEqual(second['status'], 'completed')
        self.assertEqual(second['outputs'], first['outputs'])

    def test_other_errors_still_stop_when_on(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base/'in.mp4'
            source_video(source, audio=True, duration=2)
            with mock.patch('teodub.asr.transcribe', side_effect=ValueError('Lỗi mạng khác.')):
                result = pipeline.run(config(base, source, keep_sound_without_speech=True))
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['message'], 'Lỗi mạng khác.')


if __name__ == '__main__':
    unittest.main()
