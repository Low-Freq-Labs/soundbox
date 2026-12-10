"""Actual Qt guide pixels retain authored phase and zoom-dependent ink width."""
import unittest

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from desktop.waveform_view import WaveformBar


class GridZoomPresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.wave = WaveformBar()
        self.wave.resize(800, 166)
        self.addCleanup(self.wave.deleteLater)

    def render(self, zoom, beats, *, anchor=460.25, background=(13, 14, 18)):
        self.wave.set_zoom(zoom, emit=False)
        self.wave.set_grid(beats)
        self.wave._position_ms = 20000 - (anchor - 400) * 1000 / zoom
        image = QImage(1600, 332, QImage.Format.Format_RGBA8888)
        image.setDevicePixelRatio(2)
        image.fill(QColor(*background))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.wave._paint_grid(painter, 400, 166)
        painter.end()
        return image

    def ink(self, image, center, color, background=(13, 14, 18), *, y=130):
        # Pixel coverage is measured from the painted color; no pen or zoom
        # implementation value is read to establish the expected width.
        values = []
        channel = max(range(3), key=lambda i: abs(color[i] - background[i]))
        for x in range(max(0, int(center*2)-6), min(image.width(), int(center*2)+7)):
            rgb = image.pixelColor(x, y).getRgb()[:3]
            coverage = (rgb[channel] - background[channel]) / (color[channel] - background[channel])
            if rgb == (5, 6, 8):
                coverage = 0.  # the independent casing is not core ink
            values.append((x + .5, max(0., min(1., coverage))))
        total = sum(alpha for _x, alpha in values)
        self.assertGreater(total, 0)
        centroid = sum(x*alpha for x, alpha in values) / total / 2
        return total / 2, centroid, max(alpha for _x, alpha in values)

    def test_all_thirteen_zooms_keep_wide_ticks_and_grow_close_white_cores(self):
        zooms = (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500)
        wide_widths={1:[],2:[]}
        wide_lengths={1:[],2:[]}
        for zoom in zooms:
            for beat,marker in ((2,(125,132,148)),(1,(255,55,88))):
                with self.subTest(zoom=zoom,beat=beat):
                    image=self.render(zoom,[[beat,20000,120]])
                    core=(255,255,255)
                    wide=zoom<=128
                    focus=max(0.,min(1.,(zoom-64.)/320.))
                    focus=focus*focus*(3-2*focus)
                    contrast=max(0.,min(1.,(zoom-128.)/128.))
                    contrast=contrast*contrast*(3-2*contrast)
                    tick_focus=max(0.,min(1.,(zoom-24.)/104.))
                    tick_focus=tick_focus*tick_focus*(3-2*tick_focus)
                    nominal=(1.1+.3*tick_focus if beat==1 else .9+.25*tick_focus) if wide else (
                        1.+contrast if beat==1 else .9*(1.+focus))
                    # Alias-off Qt retains exact integer device widths;
                    # fractional widths fill centers inside the rectangle.
                    expected=(nominal if (nominal*2).is_integer() else
                        sum(abs((x+.5)-460.25*2)<nominal for x in range(908,934))/2)
                    for y in ((100,328) if wide else (200,)):
                        width,center,peak=self.ink(image,460.25,marker if wide and beat==1 else core,y=y)
                        self.assertEqual(width,expected)
                        self.assertAlmostEqual(center,460.25,delta=.26)
                        self.assertEqual(peak,1.)
                    if wide:
                        tick_color=marker if beat==1 else core
                        length=(4. if beat==1 else 3.)+3*tick_focus
                        top=[]
                        for y in range(94,120):
                            painted=98-nominal <= y+.5 < 98+2*length+nominal
                            self.assertEqual(image.pixelColor(920,y).getRgb()[:3],
                                             tick_color if painted else (13,14,18))
                            if painted:top.append(y)
                        self.assertEqual(min(top),97)
                        for y in range(312,332):
                            painted=y+.5 >= 332-2*length-nominal
                            self.assertEqual(image.pixelColor(920,y).getRgb()[:3],
                                             tick_color if painted else (13,14,18))
                        wide_widths[beat].append(expected)
                        wide_lengths[beat].append(len(top)/2)
                    for y in (120,200,310):
                        self.assertEqual(image.pixelColor(920,y).getRgb()[:3],
                                         (13,14,18) if wide else core)
                    factor=(.55+.45*contrast) if beat==1 else (.5+.5*focus)
                    for low,high,base in ((94,112,98),(320,332,331)):
                        triangle=[(x,y) for y in range(low,high)
                            for x in range(908,934)
                            if image.pixelColor(x,y).getRgb()[:3]==marker]
                        if wide:
                            # The colored tick has only stem width; a triangle
                            # would paint these six-pixel-separated flanks.
                            for x in (914,926):
                                for y in range(low,high):
                                    self.assertEqual(image.pixelColor(x,y).getRgb()[:3],(13,14,18))
                            continue
                        self.assertTrue(triangle)
                        xs,ys=zip(*triangle)
                        self.assertEqual(min(ys) if base==98 else max(ys),base)
                        self.assertAlmostEqual((max(ys)-min(ys)+1)/2,5*factor,delta=.5)
                        self.assertAlmostEqual((max(xs)-min(xs)+1)/2,8*factor-.4,delta=.5)
                        self.assertAlmostEqual(len(triangle)/4,20*factor*factor,delta=1.)
                        self.assertAlmostEqual(sum(x+.5 for x in xs)/len(xs)/2,460.25,delta=.15)

        for beat in (1,2):
            self.assertTrue(all(a<=b for a,b in zip(wide_widths[beat],wide_widths[beat][1:])))
            self.assertTrue(all(a<=b for a,b in zip(wide_lengths[beat],wide_lengths[beat][1:])))
            self.assertGreaterEqual(wide_lengths[beat][-1]-wide_lengths[beat][0],3.)

    def test_fractional_anchors_keep_white_cores_and_dark_rims_on_dark_and_bright_surfaces(self):
        for background in ((13, 14, 18), (230, 110, 40)):
            for anchor in (460., 460.25, 460.5, 460.75):
                for beat in (2, 1):
                    with self.subTest(background=background, anchor=anchor, beat=beat):
                        color = (255, 255, 255)
                        image = self.render(1500, [[beat, 20000, 120]], anchor=anchor, background=background)
                        width, center, peak = self.ink(image, anchor, color, background)
                        self.assertGreaterEqual(width, 1.5)
                        self.assertLessEqual(width, 2.)
                        self.assertAlmostEqual(center, anchor, delta=.26)
                        self.assertEqual(peak, 1.)
                        self.assertEqual(image.pixelColor(round(anchor*2), 130).getRgb()[:3], color)
                        white = [x for x in range(round(anchor*2)-6,round(anchor*2)+7)
                            if image.pixelColor(x,130).getRgb()[:3] == color]
                        self.assertTrue(white)
                        for x in (min(white)-1,max(white)+1):
                            self.assertEqual(image.pixelColor(x,130).getRgb()[:3],(5,6,8))
                        self.assertEqual(image.pixelColor(200, 130).getRgb()[:3], background)
                        self.assertEqual(image.pixelColor(round(anchor*2), 50).getRgb()[:3], background)

    def test_hot_cue_stays_full_height_and_widens_without_changing_flag_or_mini(self):
        import math

        self.wave._duration_ms = 40000
        cues = [dict(kind='hot', slot=0, position_ms=20000),
                dict(kind='hot', slot=1, position_ms=25000)]
        reference_flag = reference_mini = None
        background=(13,14,18)
        cue_color=(255,55,111)

        def smooth(value):
            value=max(0.,min(1.,value))
            return value*value*(3-2*value)

        def depth(zoom,beat):
            if zoom<=128:
                return (4. if beat==1 else 3.)+3*smooth((zoom-24.)/104.)
            factor=(.55+.45*smooth((zoom-128.)/128.) if beat==1
                    else .5+.5*smooth((zoom-64.)/320.))
            return 5*factor

        def capture(zoom,anchor,beats,visible_cues):
            self.wave.set_cues(visible_cues)
            self.wave.set_zoom(zoom,emit=False)
            self.wave.set_grid(beats)
            self.wave._position_ms=20000-(anchor-400.)*1000/zoom
            image=QImage(1600,332,QImage.Format.Format_RGBA8888)
            image.setDevicePixelRatio(2)
            image.fill(QColor(*background))
            painter=QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,False)
            self.wave._paint_grid(painter,400,166)
            self.wave._paint_cues(painter,400,166)
            painter.end()
            return image

        def pixels(image,roi):
            cropped=image.copy(*roi)
            return bytes(cropped.constBits())

        def bottom_priority(combined,grid,plain,zoom,beat,anchor,*,aligned):
            top=math.floor((166-depth(zoom,beat)-1)*2)
            left=int(anchor*2)-14
            marker=(255,55,88) if beat==1 else (125,132,148)
            footprint=[]
            untouched=[]
            for y in range(top,332):
                for x in range(left,left+30):
                    original=grid.pixelColor(x,y).getRgb()[:3]
                    covered=(original!=background if zoom<=128 else original==marker)
                    if covered:
                        footprint.append((x,y))
                        self.assertEqual(combined.pixelColor(x,y).getRgb()[:3],original)
                    elif aligned or original==background:
                        untouched.append((x,y))
                        # Preserve the cue in every raster hole above or
                        # beside the marker tip; no rectangular clearance.
                        self.assertEqual(combined.pixelColor(x,y).getRgb()[:3],
                                         plain.pixelColor(x,y).getRgb()[:3])
            self.assertTrue(footprint,'grid-only bottom marker footprint missing')
            self.assertTrue(untouched)

        zooms=(24,32,48,64,92,128,184,256,384,576,864,1152,1500)
        for zoom in zooms:
            for anchor in (460.,460.25,460.5,460.75):
                with self.subTest(zoom=zoom,anchor=anchor):
                    plain=capture(zoom,anchor,[],cues)
                    for beat in (1,2):
                        beats=[[beat,20000,120]]
                        grid=capture(zoom,anchor,beats,[])
                        combined=capture(zoom,anchor,beats,cues)
                        # Keep the strong no-white middle oracle while the
                        # bottom marker now has its own independent priority.
                        roi=(int(anchor*2)-12,140,26,160)
                        self.assertEqual(pixels(combined,roi),pixels(plain,roi))
                        bottom_priority(combined,grid,plain,zoom,beat,anchor,aligned=True)
                    for point in (70,95,120,145):
                        width,center,peak=self.ink(plain,anchor,cue_color,y=point*2)
                        nominal=1.1+.9*smooth((zoom-128.)/128.)
                        expected=(nominal if (nominal*2).is_integer() else
                            sum(abs((x+.5)-anchor*2)<nominal
                                for x in range(int(anchor*2)-6,int(anchor*2)+7))/2)
                        self.assertEqual(width,expected)
                        self.assertAlmostEqual(center,anchor,delta=.26)
                        self.assertEqual(peak,1.)
                    if anchor==460.:
                        flag=plain.copy(896,98,48,34)
                        mini=plain.copy(978,0,44,58)
                        if reference_flag is None:
                            reference_flag,reference_mini=flag,mini
                        else:
                            self.assertEqual(bytes(flag.constBits()),bytes(reference_flag.constBits()))
                            self.assertEqual(bytes(mini.constBits()),bytes(reference_mini.constBits()))
            # A nearby independent beat can intersect the stem's footprint
            # without sharing its timestamp. Its bottom marker still wins.
            near_plain=capture(zoom,460.25,[],cues)
            for beat in (1,2):
                shift=max(1,round(750/zoom))
                beats=[[beat,20000+shift,120]]
                grid=capture(zoom,460.25,beats,[])
                combined=capture(zoom,460.25,beats,cues)
                bottom_priority(combined,grid,near_plain,zoom,beat,460.25,aligned=False)
        plain=capture(1500,460.25,[],cues)
        self.assertEqual(plain.pixelColor(920,331).getRgb()[:3],cue_color)
        far=capture(1500,460.25,[[1,21000,120]],cues)
        self.assertEqual(pixels(far,(908,140,32,192)),pixels(plain,(908,140,32,192)))
        near=capture(1500,460.25,[[1,20001,120]],cues)
        self.assertNotEqual(pixels(near,(908,140,32,160)),pixels(plain,(908,140,32,160)))
        restored=capture(1500,460.25,[[1,20000,120]],[])
        self.assertEqual(restored.pixelColor(920,200).getRgb()[:3],(255,255,255))

    def test_variable_tempo_authored_positions_and_half_open_clipping_remain_exact(self):
        rows = [[2, 20000, 90], [3, 20667, 180], [4, 21000, 180], [1, 21333, 180]]
        image = self.render(384, rows, anchor=100.25)
        for beat, millis, _tempo in rows:
            center = 100.25 + (millis-20000)*.384
            color = (255, 255, 255)
            width, actual, _peak = self.ink(image, center, color)
            self.assertAlmostEqual(actual, center, delta=.26)
            if beat == 1:
                self.assertAlmostEqual(width, 2., delta=.025)
            else:
                self.assertGreaterEqual(width, 1.5)
                self.assertLessEqual(width, 2.)
        for anchor in (-.25, 800.):
            clipped = self.render(384, [[2, 20000, 120]], anchor=anchor)
            blank = QImage(clipped.size(), clipped.format())
            blank.fill(QColor(13, 14, 18))
            self.assertEqual(bytes(clipped.constBits()), bytes(blank.constBits()))

