import json
from app.crimson_desert import skills
from .install_crimson_desert_quests import Command as ReleaseInstaller


class Command(ReleaseInstaller):
    help = 'Verify and stage the reviewed Crimson Desert skill families and exact aliases.'
    release_module = skills
    release_label = 'skills'

    def validate_feed(self, name, rows):
        pass  # The base installer verifies hash/count; aliases need joint validation.

    def validate_stage(self, stage):
        feeds = {}
        for key, name in skills.FEEDS.items():
            with (stage/name).open() as stream:
                feeds[key] = [json.loads(line) for line in stream if line.strip()]
        skills.validate_catalog(feeds['skills'], feeds['aliases'])
        skills.validate_page_aliases(feeds['skills'],feeds['aliases'],feeds['pages'],feeds['retired'])
