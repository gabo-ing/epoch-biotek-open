"""The standard curve, drawn.

Until December 2026 a curve existed in this program only as slope, intercept
and r-squared, and those cannot show the thing a person checks by eye: whether
the points lie on what was fitted through them. A standard that is visibly off
the line is obvious in a picture and invisible in an r-squared of 0,99.

The plot opens in a window of its own rather than inside the curve card. That
is deliberate and worth keeping: the card's height is the main window's, this
program runs on three machines of different sizes, and a separate window
cannot push the main layout off any of them.

These drive the real widget on a real display. With no display they return
early, like every other GUI test here.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from epoch_open import gui_curve, ui
    from epoch_open.curve import Standard, fit_standards, read_against
    IMPORTED = True
except ImportError:          # no tkinter on this machine
    gui_curve = ui = None
    IMPORTED = False


WELLS = ["A1", "B1", "C1", "D1", "E1", "F1"]

BENT = [(0, 0.000), (10, 0.200), (20, 0.380),
        (30, 0.540), (40, 0.680), (50, 0.800)]
# Five standards with D1 mis-pipetted; stays a straight line and names D1.
ONE_BAD = [(0, 0.000), (5, 0.100), (10, 0.200), (20, 0.250), (40, 0.800)]


def _app():
    if not IMPORTED:
        return None
    try:
        return gui_curve.App(None)
    except Exception:        # no X display
        return None


def _standards(points):
    return tuple(Standard(well=w, concentration=c, absorbance=a)
                 for w, (c, a) in zip(WELLS, points))


def _loaded(app, points, samples=()):
    fit = fit_standards(_standards(points))
    app.fits = {530: fit}
    app.results = [read_against(w, {530: a}, fit) for w, a in samples]
    app._refresh_curve()
    return fit


def _plot_window(app):
    app._show_plot()
    app.update_idletasks()
    tops = [w for w in app.winfo_children() if w.winfo_class() == "Toplevel"]
    assert tops, "no plot window opened"
    window = tops[0]
    canvas = [c for c in window.winfo_children()
              if c.winfo_class() == "Canvas"][0]
    return window, canvas


def _items(canvas, kind):
    return [i for i in canvas.find_all() if canvas.type(i) == kind]


class TestTheButtonFollowsTheCurve:

    def test_it_is_shut_until_there_is_something_to_draw(self):
        app = _app()
        if app is None:
            return
        try:
            assert str(app.plot_button.cget("state")) == "disabled"
        finally:
            app.destroy()

    def test_it_opens_once_a_curve_exists(self):
        app = _app()
        if app is None:
            return
        try:
            _loaded(app, BENT)
            assert str(app.plot_button.cget("state")) == "normal"
        finally:
            app.destroy()


class TestWhatIsDrawn:

    def test_every_standard_gets_a_mark_and_its_well_name(self):
        app = _app()
        if app is None:
            return
        try:
            _loaded(app, BENT)
            _window, canvas = _plot_window(app)
            labels = [canvas.itemcget(i, "text") for i in _items(canvas, "text")]
            for well in WELLS:
                assert well in labels, f"{well} is not on the plot"
            assert len(_items(canvas, "oval")) == len(BENT)
        finally:
            app.destroy()

    def test_the_samples_are_drawn_too_and_do_not_hide_a_standard(self):
        app = _app()
        if app is None:
            return
        try:
            _loaded(app, BENT, samples=[("A3", 0.500), ("B3", 0.300)])
            _window, canvas = _plot_window(app)
            ovals = _items(canvas, "oval")
            assert len(ovals) == len(BENT) + 2
            # The standards are drawn last, so they sit on top.
            standard_colours = {canvas.itemcget(i, "fill") for i in ovals[-6:]}
            assert ui.PANEL not in standard_colours
        finally:
            app.destroy()

    def test_a_blamed_standard_is_drawn_in_red(self):
        """The whole reason to look at the picture."""
        app = _app()
        if app is None:
            return
        try:
            fit = _loaded(app, ONE_BAD)
            blamed = {n.well for n in fit.notes if n.well}
            assert blamed == {"D1"}, f"fixture no longer blames D1: {blamed}"
            _window, canvas = _plot_window(app)
            reds = [i for i in _items(canvas, "oval")
                    if canvas.itemcget(i, "fill") == ui.BAD]
            assert len(reds) == 1, "the bad standard is not marked out"
        finally:
            app.destroy()

    def test_the_fitted_model_is_drawn_as_a_curve_not_a_chord(self):
        """A quadratic has to look bent, or the picture lies about the fit."""
        app = _app()
        if app is None:
            return
        try:
            fit = _loaded(app, BENT)
            assert fit.model == "quadratic", "fixture is no longer a curve"
            _window, canvas = _plot_window(app)
            drawn = [i for i in _items(canvas, "line")
                     if len(canvas.coords(i)) > 4]
            assert drawn, "the fit was not drawn"
            points = canvas.coords(drawn[0])
            xs = points[0::2]
            ys = points[1::2]
            # Straightness test: compare the middle of the drawn model with
            # the straight chord between its ends. A line sits on the chord.
            mid = len(xs) // 2
            chord_y = ys[0] + (ys[-1] - ys[0]) * (
                (xs[mid] - xs[0]) / (xs[-1] - xs[0]))
            assert abs(ys[mid] - chord_y) > 3, "drawn as a straight line"
        finally:
            app.destroy()


class TestItDoesNotFallOver:

    def test_the_axis_numbers_use_the_lab_decimal_separator(self):
        app = _app()
        if app is None:
            return
        try:
            _loaded(app, BENT)
            _window, canvas = _plot_window(app)
            numbers = [canvas.itemcget(i, "text")
                       for i in _items(canvas, "text")]
            wrong = [t for t in numbers
                     if "." in t and gui_curve.TEXT["decimal"] == ","]
            assert not wrong, f"a point where the lab writes a comma: {wrong}"
        finally:
            app.destroy()

    def test_standards_that_all_read_the_same_do_not_divide_by_zero(self):
        app = _app()
        if app is None:
            return
        try:
            _loaded(app, [(0, 0.3), (10, 0.3), (20, 0.3),
                          (30, 0.3), (40, 0.3), (50, 0.3)])
            _window, canvas = _plot_window(app)
            assert canvas.find_all(), "nothing was drawn at all"
        finally:
            app.destroy()

    def test_standards_all_at_one_concentration_do_not_divide_by_zero(self):
        app = _app()
        if app is None:
            return
        try:
            _loaded(app, [(10, 0.1), (10, 0.2), (10, 0.3),
                          (10, 0.4), (10, 0.5), (10, 0.6)])
            _window, canvas = _plot_window(app)
            assert canvas.find_all(), "nothing was drawn at all"
        finally:
            app.destroy()

    def test_the_window_closes_without_taking_the_program_with_it(self):
        app = _app()
        if app is None:
            return
        try:
            _loaded(app, BENT)
            window, _canvas = _plot_window(app)
            window.destroy()
            app.update_idletasks()
            # The main window is still usable, and can open another.
            assert str(app.plot_button.cget("state")) == "normal"
            window2, canvas2 = _plot_window(app)
            assert canvas2.find_all()
            window2.destroy()
        finally:
            app.destroy()
