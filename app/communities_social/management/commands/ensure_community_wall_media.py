from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Create the supplemental community wall image table if it is missing.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text("""
                CREATE TABLE IF NOT EXISTS web_community_post_images (
                    id INT NOT NULL AUTO_INCREMENT,
                    post_id INT NOT NULL,
                    image_url VARCHAR(500) NOT NULL,
                    thumbnail_url VARCHAR(500) NOT NULL,
                    sort_order INT NOT NULL DEFAULT 0,
                    file_size INT NOT NULL DEFAULT 0,
                    width INT NULL,
                    height INT NULL,
                    created_at BIGINT NOT NULL,
                    PRIMARY KEY (id),
                    INDEX idx_community_post_image_post (post_id, sort_order),
                    CONSTRAINT fk_community_post_image_post
                        FOREIGN KEY (post_id) REFERENCES web_community_posts(id)
                        ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
            """))

        self.stdout.write(self.style.SUCCESS(
            'Community wall media schema is ready.'
        ))
