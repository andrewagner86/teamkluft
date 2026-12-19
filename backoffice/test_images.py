import io
import os
import time
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from PIL import Image

from catalog.images import LARGE, SMALL, rendition_name
from catalog.models import Font, Product, ProductImage
from tenants.context import tenant_context

from .test_catalog import MEDIA_ROOT, CatalogAdminTestCase


def photo_upload(size=(3000, 2000), mode="RGB", fmt="JPEG", name="foto.jpg", exif_rotate=False):
    image = Image.new(mode, size, (200, 30, 30, 128) if mode == "RGBA" else "red")
    buffer = io.BytesIO()
    kwargs = {}
    if exif_rotate:
        exif = Image.Exif()
        exif[0x0112] = 6  # Orientation: um 90° drehen
        kwargs["exif"] = exif
    image.save(buffer, fmt, **kwargs)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=f"image/{fmt.lower()}")


def exists(name):
    return (Path(MEDIA_ROOT) / name).is_file()


class ImageTestCase(CatalogAdminTestCase):
    def upload(self, product, upload):
        with self.captureOnCommitCallbacks(execute=True):
            self.post(f"/manage/catalog/products/{product.pk}/images/", {"image": upload, "sort_order": 0})
        return product.images.order_by("-pk").first()


class ImageProcessingTests(ImageTestCase):
    def test_large_photo_is_downscaled_and_renditions_created(self):
        product = self.create_product()
        image = self.upload(product, photo_upload())
        self.assertTrue(image.image.name.endswith(".jpg"))
        with Image.open(image.image.path) as stored:
            self.assertEqual(stored.size, (2000, 1333))
            self.assertNotIn("exif", stored.info)
        for width in (SMALL, LARGE):
            with Image.open(Path(MEDIA_ROOT) / rendition_name(image.image.name, width)) as rendition:
                self.assertEqual(rendition.format, "WEBP")
                self.assertEqual(rendition.width, width)
        self.assertTrue(image.small_url.endswith(".w480.webp"))

    def test_exif_orientation_applied(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(1600, 800), exif_rotate=True))
        with Image.open(image.image.path) as stored:
            self.assertEqual(stored.size, (800, 1600))

    def test_transparent_png_stays_png(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(500, 500), mode="RGBA", fmt="PNG", name="logo.png"))
        self.assertTrue(image.image.name.endswith(".png"))
        with Image.open(image.image.path) as stored:
            self.assertEqual(stored.mode, "RGBA")

    def test_small_image_not_upscaled(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(300, 200)))
        with Image.open(Path(MEDIA_ROOT) / rendition_name(image.image.name, LARGE)) as rendition:
            self.assertEqual(rendition.size, (300, 200))

    def test_missing_rendition_is_created_on_demand(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(1000, 800)))
        small = Path(MEDIA_ROOT) / rendition_name(image.image.name, SMALL)
        small.unlink()
        self.assertTrue(image.small_url.endswith(".w480.webp"))
        self.assertTrue(small.is_file())

    def test_shop_uses_renditions(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(1000, 800)))
        response = self.get(f"/manage/catalog/products/{product.pk}/")
        self.assertContains(response, image.small_url)


class FileCleanupTests(ImageTestCase):
    def test_deleting_image_removes_original_and_renditions(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(1000, 800)))
        names = [image.image.name, rendition_name(image.image.name, SMALL), rendition_name(image.image.name, LARGE)]
        self.assertTrue(all(exists(n) for n in names))
        with self.captureOnCommitCallbacks(execute=True):
            self.post(f"/manage/catalog/products/{product.pk}/images/{image.pk}/delete/")
        self.assertFalse(any(exists(n) for n in names))

    def test_deleting_product_removes_all_image_files(self):
        product = self.create_product()
        first = self.upload(product, photo_upload(size=(800, 600)))
        second = self.upload(product, photo_upload(size=(800, 600)))
        names = [f.image.name for f in (first, second)]
        with self.captureOnCommitCallbacks(execute=True):
            self.post(f"/manage/catalog/products/{product.pk}/delete/")
        self.assertFalse(Product.all_objects.filter(pk=product.pk).exists())
        for name in names:
            self.assertFalse(exists(name))
            self.assertFalse(exists(rendition_name(name, SMALL)))

    def test_replacing_size_chart_removes_old_file(self):
        product = self.create_product()
        with tenant_context(self.tenant), self.captureOnCommitCallbacks(execute=True):
            product.size_chart = photo_upload(size=(2400, 1200), name="tabelle.jpg")
            product.save()
        old = product.size_chart.name
        self.assertTrue(exists(old))
        with Image.open(Path(MEDIA_ROOT) / old) as stored:
            self.assertEqual(stored.width, 2000)
        with tenant_context(self.tenant), self.captureOnCommitCallbacks(execute=True):
            product.size_chart = photo_upload(size=(400, 300), name="neu.jpg")
            product.save()
        self.assertFalse(exists(old))
        self.assertTrue(exists(product.size_chart.name))

    def test_rolled_back_delete_keeps_files(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(800, 600)))
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            ProductImage.objects.filter(pk=image.pk).first().delete()
        self.assertTrue(exists(image.image.name))  # erst nach dem Commit gelöscht
        self.assertEqual(len(callbacks), 1)

    def test_deleting_font_removes_file(self):
        with tenant_context(self.tenant), self.captureOnCommitCallbacks(execute=True):
            font = Font(name="Test")
            font.file.save("schrift.ttf", ContentFile(b"ttf"), save=False)
            font.save()
        name = font.file.name
        self.assertTrue(exists(name))
        with self.captureOnCommitCallbacks(execute=True):
            self.post(f"/manage/catalog/fonts/{font.pk}/delete/")
        self.assertFalse(exists(name))


class CleanupCommandTests(ImageTestCase):
    def test_reports_and_deletes_only_orphans(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(800, 600)))
        orphan = Path(MEDIA_ROOT) / f"tenants/{self.tenant.pk}/products/verwaist.jpg"
        orphan.write_bytes(b"x")
        fresh = Path(MEDIA_ROOT) / f"tenants/{self.tenant.pk}/products/gerade-hochgeladen.jpg"
        fresh.write_bytes(b"x")
        old = time.time() - 7200
        for path in Path(MEDIA_ROOT).rglob("*"):
            if path.is_file() and path != fresh:
                os.utime(path, (old, old))

        out = io.StringIO()
        call_command("cleanup_media", stdout=out)
        self.assertIn("verwaist.jpg", out.getvalue())
        self.assertNotIn(image.image.name, out.getvalue())
        self.assertNotIn("gerade-hochgeladen", out.getvalue())
        self.assertTrue(orphan.exists())

        call_command("cleanup_media", "--delete", stdout=io.StringIO())
        self.assertFalse(orphan.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(exists(image.image.name))
        self.assertTrue(exists(rendition_name(image.image.name, SMALL)))
