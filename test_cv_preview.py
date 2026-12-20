import io
import json
import unittest
import zipfile
from PIL import Image
import api
import cv_preview
import test_cv_upload_safety as fixtures


class PrivateCvPreviewTest(unittest.TestCase):
    setUp = fixtures.CvUploadSafetyTest.setUp

    def saved_cv(self):
        directory = self.uploads / self.user_id
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / 'cv.png'
        Image.new('RGB', (1000, 1400), 'green').save(path)
        return path

    def test_preview_is_private_and_does_not_consume_cv_uploads(self):
        self.saved_cv()
        self.assertEqual(self.client.get('/me/cv/preview').status_code, 401)
        response = self.client.get('/me/cv/preview', headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['count'], 1)
        self.assertIsNone(data['choice'])
        page = self.client.get('/me/cv/preview/0', headers=self.headers, params={'version':data['version']})
        self.assertEqual(page.status_code, 200, page.text[:100] if page.status_code != 200 else '')
        self.assertIn('no-store', page.headers['cache-control'])
        self.assertEqual(Image.open(io.BytesIO(page.content)).size, (1000, 1400))
        other = self.client.post('/auth/register', json={'email':'other-photo@example.com','password':'synthetic-password-123','display_name':'Other'})
        other_headers = {'Authorization':'Bearer '+other.json()['access_token']}
        self.assertEqual(self.client.get('/me/cv/preview', headers=other_headers).status_code, 404)
        self.assertEqual(self.client.get('/me/cv/preview/0', headers=other_headers).status_code, 404)

    def test_choice_is_per_cv_and_manual_photo_is_saved_before_artist_exists(self):
        path = self.saved_cv()
        self.client.put('/me/headshot/choice', headers=self.headers, json={'choice':'later'})
        self.assertEqual(self.client.get('/me/cv/preview',headers=self.headers).json()['choice'],'later')
        photo = io.BytesIO(); Image.new('RGB',(200,300),'blue').save(photo,'JPEG')
        result = self.client.put('/me/headshot',headers=self.headers,files={'headshot':('headshot.jpg',photo.getvalue(),'image/jpeg')})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(self.client.get('/me/cv/preview',headers=self.headers).json()['choice'],'selected')
        previous = cv_preview.version(path)
        Image.new('RGB',(500,700),'white').save(path)
        self.assertIsNone(self.client.get('/me/cv/preview',headers=self.headers).json()['choice'])
        self.assertEqual(self.client.get('/me/cv/preview/0',headers=self.headers,params={'version':previous}).status_code,409)

    def test_pdf_pages_and_word_embedded_photos_can_be_selected(self):
        path = self.saved_cv()
        import pymupdf
        pdf = path.with_suffix('.pdf')
        with pymupdf.open() as document:
            document.new_page(); document.new_page(); document.save(pdf)
        self.assertEqual(cv_preview.metadata(pdf)['count'],2)
        self.assertGreater(len(cv_preview.render(pdf,1)),1000)
        photo=io.BytesIO(); Image.new('RGB',(300,400),'red').save(photo,'PNG')
        word = path.with_suffix('.docx')
        with zipfile.ZipFile(word,'w') as archive:
            archive.writestr('word/media/image1.png',photo.getvalue())
        self.assertEqual(cv_preview.metadata(word)['kind'],'photos')
        self.assertEqual(cv_preview.metadata(word)['count'],1)
        self.assertEqual(Image.open(io.BytesIO(cv_preview.render(word,0))).size,(300,400))
        with self.assertRaises(ValueError): cv_preview.render(word,99)
