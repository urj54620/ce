#core/storage_backends.py
import os
from storages.backends.gcloud import GoogleCloudStorage

class MCQPaperStorage(GoogleCloudStorage):
    file_overwrite = False

    def __init__(self, *args, **kwargs):
        # Explicitly pass bucket name at init time
        if 'bucket_name' not in kwargs:
            kwargs['bucket_name'] = os.environ.get('GS_BUCKET_NAME')
        super().__init__(*args, **kwargs)

    @property
    def location(self):
        return 'mcq_papers'