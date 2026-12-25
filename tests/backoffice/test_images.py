import io
import os
import time
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from PIL import Image

from catalog.images import LARGE, MIN_SIZE, SMALL, rendition_name, standardize
from catalog.models import Font, Product, ProductImage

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
        with Image.open(image.original.path) as original:
            self.assertEqual(original.size, (2000, 1333))
            self.assertNotIn("exif", original.info)
        with Image.open(image.image.path) as stored:
            self.assertEqual(stored.size, (2000, 2000))  # quadratisch standardisiert
            self.assertNotIn("exif", stored.info)
        for width in (SMALL, LARGE):
            with Image.open(Path(MEDIA_ROOT) / rendition_name(image.image.name, width)) as rendition:
                self.assertEqual(rendition.format, "WEBP")
                self.assertEqual(rendition.width, width)
        self.assertTrue(image.small_url.endswith(".w480.webp"))

    def test_exif_orientation_applied(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(1600, 800), exif_rotate=True))
        with Image.open(image.original.path) as stored:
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
            self.assertEqual(rendition.size, (LARGE, LARGE))  # auf 1600 px vergrößert, Fassung 1200 px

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
        response = self.get(f"/manage/catalog/products/{product.pk}/images/")
        self.assertContains(response, image.small_url)


class FileCleanupTests(ImageTestCase):
    def test_deleting_image_removes_original_and_renditions(self):
        product = self.create_product()
        image = self.upload(product, photo_upload(size=(1000, 800)))
        names = [image.image.name, image.original.name,
                 rendition_name(image.image.name, SMALL), rendition_name(image.image.name, LARGE)]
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
        self.assertFalse(Product.objects.filter(pk=product.pk).exists())
        for name in names:
            self.assertFalse(exists(name))
            self.assertFalse(exists(rendition_name(name, SMALL)))

    def test_replacing_size_chart_removes_old_file(self):
        product = self.create_product()
        with self.captureOnCommitCallbacks(execute=True):
            product.size_chart = photo_upload(size=(2400, 1200), name="tabelle.jpg")
            product.save()
        old = product.size_chart.name
        self.assertTrue(exists(old))
        with Image.open(Path(MEDIA_ROOT) / old) as stored:
            self.assertEqual(stored.width, 2000)
        with self.captureOnCommitCallbacks(execute=True):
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
        self.assertEqual(len(callbacks), 2)  # Bild und Original

    def test_deleting_font_removes_file(self):
        with self.captureOnCommitCallbacks(execute=True):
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
        orphan = Path(MEDIA_ROOT) / "products/verwaist.jpg"
        orphan.write_bytes(b"x")
        fresh = Path(MEDIA_ROOT) / "products/gerade-hochgeladen.jpg"
        fresh.write_bytes(b"x")
        old = time.time() - 7200
        for path in Path(MEDIA_ROOT).rglob("*"):
            if path.is_file() and path != fresh:
                os.utime(path, (old, old))

        out = io.StringIO()
        call_command("cleanup_media", stdout=out)
        self.assertIn("verwaist.jpg", out.getvalue())
        self.assertNotIn(image.image.name, out.getvalue())
        self.assertNotIn(image.original.name, out.getvalue())
        self.assertNotIn("gerade-hochgeladen", out.getvalue())
        self.assertTrue(orphan.exists())

        call_command("cleanup_media", "--delete", stdout=io.StringIO())
        self.assertFalse(orphan.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(exists(image.image.name))
        self.assertTrue(exists(rendition_name(image.image.name, SMALL)))


def product_photo(size=(1000, 600), background="white", box=(100, 200, 300, 400), color="blue"):
    """Foto mit einfarbigem Hintergrund und einem farbigen Rechteck (links, oben, rechts, unten)."""
    image = Image.new("RGB", size, background)
    image.paste(Image.new("RGB", (box[2] - box[0], box[3] - box[1]), color), box[:2])
    return image


def as_upload(image, name="foto.png"):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


class StandardizeTests(ImageTestCase):
    def test_trims_border_and_pads_square_with_top_left_color(self):
        result, frame = standardize(product_photo())
        self.assertEqual(frame.box, (100, 200, 300, 400))
        self.assertEqual(frame.side, 220)  # 200 px Inhalt + 5 % Rand je Seite
        self.assertEqual(result.size, (MIN_SIZE, MIN_SIZE))  # vergrößert auf die Mindestgröße
        self.assertEqual(result.getpixel((0, 0)), (255, 255, 255))
        self.assertEqual(result.getpixel((800, 800)), (0, 0, 255))

    def test_padding_uses_top_left_pixel(self):
        photo = Image.new("RGB", (400, 200), (128, 128, 128))
        photo.paste(Image.new("RGB", (200, 200), "blue"), (200, 0))
        result, _ = standardize(photo)
        self.assertEqual(result.getpixel((10, 800)), (128, 128, 128))  # aufgefüllter Rand links

    def test_noise_in_border_is_ignored(self):
        photo = product_photo()
        photo.putpixel((900, 50), (0, 0, 0))  # einzelnes Staubkorn
        _, frame = standardize(photo)
        self.assertEqual(frame.box, (100, 200, 300, 400))

    def test_transparent_background_stays_transparent(self):
        photo = Image.new("RGBA", (300, 100), (0, 0, 0, 0))
        photo.paste(Image.new("RGBA", (100, 100), (255, 0, 0, 255)), (100, 0))
        result, frame = standardize(photo)
        self.assertEqual(frame.box, (100, 0, 200, 100))
        self.assertEqual(result.mode, "RGBA")
        self.assertEqual(result.getpixel((0, 0))[3], 0)

    def test_frame_maps_positions(self):
        _, frame = standardize(product_photo())
        self.assertEqual(frame.point(0.1, 200 / 600), (10 / 220, 10 / 220))  # Ecke des Rechtecks
        x, y, w, h = frame.area(10, 50, 20, 100 / 6)
        self.assertAlmostEqual(w, 200 / 220 * 100)
        self.assertAlmostEqual(h, 100 / 220 * 100)

    def test_upload_keeps_original(self):
        product = self.create_product()
        image = self.upload(product, as_upload(product_photo()))
        with Image.open(image.original.path) as original, Image.open(image.image.path) as stored:
            self.assertEqual(original.size, (1000, 600))
            self.assertEqual(stored.size, (MIN_SIZE, MIN_SIZE))

    def test_large_image_is_limited(self):
        result, _ = standardize(Image.new("RGB", (3000, 3000), "red"))
        self.assertEqual(result.size, (2000, 2000))


class StandardizeCommandTests(ImageTestCase):
    def legacy_image(self, product, **kwargs):
        """Bild aus der Zeit vor dem Standardisieren: Datei ohne Original."""
        buffer = io.BytesIO()
        product_photo().save(buffer, "PNG")
        image = ProductImage(product=product, **kwargs)
        image.image.save("alt.png", ContentFile(buffer.getvalue()), save=False)  # gespeichert: wird nicht standardisiert
        with self.captureOnCommitCallbacks(execute=True):
            image.save()
        self.assertFalse(image.original)
        return image

    def test_standardizes_legacy_images(self):
        product = self.create_product()
        image = self.legacy_image(product)

        with self.captureOnCommitCallbacks(execute=True):
            call_command("standardize_images", stdout=io.StringIO())
        image.refresh_from_db()
        with Image.open(image.image.path) as stored, Image.open(image.original.path) as original:
            self.assertEqual(stored.size, (MIN_SIZE, MIN_SIZE))
            self.assertEqual(original.size, (1000, 600))

        out = io.StringIO()
        call_command("standardize_images", stdout=out)  # zweiter Lauf: nichts zu tun
        self.assertEqual(out.getvalue(), "")

    def test_enlarges_small_standardized_images_from_original(self):
        product = self.create_product()
        image = self.upload(product, as_upload(product_photo()))
        small, _ = standardize(product_photo(), min_size=0)  # Stand vor der Mindestgröße: 220 px
        buffer = io.BytesIO()
        small.save(buffer, "PNG")
        with self.captureOnCommitCallbacks(execute=True):
            image.image.save("klein.png", ContentFile(buffer.getvalue()), save=True)

        out = io.StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("standardize_images", stdout=out)
        self.assertIn("1 Artikelbild(er) auf 1600 px vergrößert", out.getvalue())
        image.refresh_from_db()
        with Image.open(image.image.path) as stored:
            self.assertEqual(stored.size, (MIN_SIZE, MIN_SIZE))
