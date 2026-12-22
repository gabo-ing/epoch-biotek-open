"""Colorimetric assays read against a standard curve.

The Take3 side of this project turns an absorbance into a concentration with
physics: Beer-Lambert, a known extinction coefficient, and the measured
thickness of the drop. A colorimetric assay cannot do that. The coloured
product's extinction coefficient depends on the reagent, the acid, the
temperature and how long the colour was left to develop, so nobody tabulates
it. Instead you measure known concentrations alongside the unknowns and read
the unknowns off the line they make.

That changes what the program has to be careful about:

1. **Pathlength drops out entirely.** It is the same for every well in a flat
   plate filled to the same volume, so it scales the standards and the samples
   by the same factor and cancels in the fit. There is no data sheet to copy
   and no per-well table -- but the volume really does have to be the same in
   every well, which is a pipetting discipline rather than something the
   software can check.

2. **The curve itself can be wrong.** A bad standard, a saturated top point or
   a transcription slip in the concentrations produces a confident-looking
   line and silently wrong answers for everything read against it. So the fit
   is reported with its r-squared and its residuals, and refuses rather than
   guesses when it has too little to go on.

3. **Extrapolation is not interpolation.** A sample above the top standard is
   not "high", it is unmeasured: colorimetric assays flatten off as the
   reagent is used up, so the line stops being a line exactly where the
   evidence stops. Those samples are flagged to be diluted and read again,
   never reported as a number alone.

The default assay is Salkowski for indole-3-acetic acid, read at 530 nm, but
nothing here is specific to it: the wavelength, the units and the standards
are all the caller's business.
"""

from dataclasses import dataclass, field

from . import i18n

# Where to read the coloured product. 530 nm is the usual figure for Salkowski
# IAA work, but published protocols range over 530-540 and the true peak moves
# with the reagent formulation, so this is a default to be overridden rather
# than a constant to be trusted. The program can scan for the real peak; see
# `SCAN_NM` and `peak_wavelength`.
DEFAULT_NM = 530

# An optional second wavelength, subtracted from the measurement the way 320 nm
# is on the Take3 side. In the visible it corrects for turbidity and for marks
# on the plate bottom, which affect both wavelengths about equally while the
# coloured product absorbs at only one. Off by default: the standard protocol
# does not use it, and switching it on changes the numbers, so it has to be a
# deliberate choice applied to the standards as well.
DEFAULT_REFERENCE_NM = 650

# A spread of visible wavelengths for finding where the product actually
# absorbs, in one read.
#
# Six, not nine. The count field in the 'D' assay record holds a single digit,
# so nine *fit the protocol*, and that is what this was until Gabo
# photographed Gen5's Read Step dialog on 3 November 2026: its wavelength
# selector offers 1 to 6 and stops. Whether the instrument would accept seven
# is unknown, and the software written by the people who built it never asks,
# which is reason enough not to find out during an assay.
#
# Six at 20 nm spacing covers 490-590 and brackets 530 symmetrically, which is
# about the resolution a Gaussian absorption band perhaps 40 nm wide deserves.
SCAN_NM = (490, 510, 530, 550, 570, 590)

# The most wavelengths one read may ask for, reference included.
#
# Gen5's Read Step dialog offers 1 to 6 and stops, photographed on
# 3 November 2026. The protocol's own count field holds a single digit, so
# nine would fit, but the software written by the people who built the reader
# never asks for more than six and neither does this.
MOST_WAVELENGTHS = 6

# Least-squares needs two points for a line and a third before r-squared says
# anything at all: with two points it is exactly 1 whatever they are, which
# would report a perfect curve for no reason. Five or more is normal practice.
MIN_STANDARDS = 3
THIN_STANDARDS = 4

# How good the fit has to look before the numbers read off it are reported
# without comment.
#
# This is a convention, not a measurement from this lab: 0.98 is the figure
# usually asked of a working standard curve, and 0.99 of a good one. It is
# worth saying plainly that it is weak evidence on its own -- r-squared is
# insensitive to exactly the failure that matters here, a top standard that
# has begun to saturate, because a gently bending curve still fits a line
# well. That is what `worst_residual` is reported for.
R_SQUARED_MIN = 0.98

# A single standard sitting this far off the line is called out by name, as a
# fraction of the full absorbance range the curve covers. A curve can keep a
# respectable r-squared with one badly placed point, and that point is usually
# a pipetting mistake worth knowing about.
RESIDUAL_LIMIT = 0.10

DEFAULT_UNIT = "ug/mL"


class CurveError(ValueError):
    """Raised when there is not enough to build a defensible curve."""


# Spanish, because that is the language of the lab that uses this.
_EN_MESSAGES = {
    "above_range": (
        "Absorbance ({absorbance:.3f}) is above the highest standard "
        "({top:.3f}). The curve does not reach this far: dilute the sample "
        "and read it again. The number shown is an extrapolation."
    ),
    "below_range": (
        "Absorbance ({absorbance:.3f}) is below the lowest standard. The "
        "sample is below what this curve can measure."
    ),
    "negative": (
        "Negative concentration: the sample read below the reagent blank. "
        "Usually a contaminated blank, or extra reagent in the sample well."
    ),
    "turbid": (
        "High {reference_nm} nm reference ({reference:.3f}): the well is "
        "turbid. Centrifuge or filter the supernatant and read again; "
        "scattering raises the absorbance with no colour present."
    ),
}

_EN_SHORT_MESSAGES = {
    "above_range": "Out of range: dilute and repeat",
    "below_range": "Below the curve range",
    "negative": "Negative concentration",
    "turbid": "Turbid well",
}

_EN_FIT_MESSAGES = {
    "r_squared": (
        "The curve fits poorly (r2 = {r_squared:.4f}, below {limit:.2f}). "
        "Check the standards before using these results."
    ),
    "thin": (
        "Only {n} standards. The curve holds, but with so few points a "
        "pipetting error cannot be distinguished from the true slope."
    ),
    "outlier": (
        "Standard {well} ({concentration:g} {unit}) deviates from the line "
        "more than the others. Check its dilution, or exclude it and fit "
        "again."
    ),
    "slope": (
        "The curve falls instead of rising, or is flat. More colour absorbs "
        "more, so something is inverted: standards swapped, the wrong "
        "wavelength, or reagent that did not react."
    ),
    "duplicate": (
        "Every standard has the same concentration. At least two different "
        "concentrations are needed to define a line."
    ),
    "curved": (
        "The standards bend, so a curve was fitted instead of a straight "
        "line. This is normal as the reagent is used up at the top. Samples "
        "are still read off the curve; above the top standard they are not."
    ),
}

_ES_MESSAGES = {
    "above_range": (
        "Absorbancia ({absorbance:.3f}) por encima del patron mas alto "
        "({top:.3f}). La curva no llega hasta aqui: diluye la muestra y "
        "vuelve a leerla. El numero que aparece es una extrapolacion."
    ),
    "below_range": (
        "Absorbancia ({absorbance:.3f}) por debajo del patron mas bajo. "
        "La muestra esta por debajo de lo que esta curva puede medir."
    ),
    "negative": (
        "Concentracion negativa: la muestra leyo por debajo del blanco de "
        "reactivo. Suele ser el blanco contaminado, o reactivo de mas en el "
        "pozo de la muestra."
    ),
    "turbid": (
        "Referencia {reference_nm} nm alta ({reference:.3f}): el pozo esta "
        "turbio. Centrifuga o filtra el sobrenadante y vuelve a leer; la "
        "dispersion sube la absorbancia sin que haya color."
    ),
}

MESSAGES_BY_LANGUAGE = {"en": _EN_MESSAGES, "es": _ES_MESSAGES}

MESSAGES = i18n.register({}, MESSAGES_BY_LANGUAGE)

_ES_SHORT_MESSAGES = {
    "above_range": "Fuera de curva: diluir y repetir",
    "below_range": "Por debajo de la curva",
    "negative": "Concentracion negativa",
    "turbid": "Pozo turbio",
}

SHORT_MESSAGES_BY_LANGUAGE = {"en": _EN_SHORT_MESSAGES, "es": _ES_SHORT_MESSAGES}

SHORT_MESSAGES = i18n.register({}, SHORT_MESSAGES_BY_LANGUAGE)

# Said about the curve as a whole rather than about one sample.
_ES_FIT_MESSAGES = {
    "r_squared": (
        "La curva ajusta mal (r2 = {r_squared:.4f}, por debajo de "
        "{limit:.2f}). Revisa los patrones antes de usar estos resultados."
    ),
    "thin": (
        "Solo {n} patrones. La curva se sostiene, pero con tan pocos puntos un "
        "error de pipeteo no se distingue de la pendiente real."
    ),
    "outlier": (
        "El patron {well} ({concentration:g} {unit}) se sale de la linea mas "
        "que los demas. Comprueba su dilucion, o quitalo y vuelve a ajustar."
    ),
    "slope": (
        "La curva baja en vez de subir, o es plana. Con mas color se absorbe "
        "mas, asi que algo esta al reves: patrones intercambiados, longitud "
        "de onda equivocada, o reactivo que no reacciono."
    ),
    "duplicate": (
        "Todos los patrones tienen la misma concentracion. Hacen falta al "
        "menos dos concentraciones distintas para definir una linea."
    ),
    "curved": (
        "Los patrones se curvan, asi que se ajusto una curva en lugar de una "
        "recta. Es normal cuando el reactivo se agota en la parte alta. Las "
        "muestras se leen igual sobre la curva; por encima del patron mas "
        "alto, no."
    ),
}

FIT_MESSAGES_BY_LANGUAGE = {"en": _EN_FIT_MESSAGES, "es": _ES_FIT_MESSAGES}

FIT_MESSAGES = i18n.register({}, FIT_MESSAGES_BY_LANGUAGE)


@dataclass(frozen=True)
class Note:
    """Something worth saying about a result or about the curve."""

    code: str
    message: str
    # Which well the note is about, when it is about one. Carried as a field
    # rather than parsed back out of the message: the message is Spanish prose
    # meant for a person, and reading a well name out of it again would make
    # the screen's colouring depend on the wording of a sentence.
    well: str = ""

    @property
    def short(self) -> str:
        return SHORT_MESSAGES.get(self.code, self.message)

    def __str__(self) -> str:
        return self.message


def note(code: str, well: str = "", **params) -> Note:
    """Build a note from its code and the numbers that go in the message.

    `well` is both a field on the note and available to the message, because
    the sentence names the well and the screen colours it: `format` ignores
    the keywords a given message does not use.
    """
    table = MESSAGES if code in MESSAGES else FIT_MESSAGES
    return Note(code=code, message=table[code].format(well=well, **params),
                well=well)


@dataclass(frozen=True)
class Standard:
    """One well of known concentration, with the absorbance it gave."""

    well: str
    concentration: float
    absorbance: float


@dataclass(frozen=True)
class Fit:
    """The line through the standards, and how much it should be trusted.

    `absorbance = slope * concentration + intercept`, with absorbances already
    corrected for the reagent blank.
    """

    slope: float
    intercept: float
    r_squared: float
    standards: tuple
    unit: str = DEFAULT_UNIT
    notes: tuple = ()
    # The quadratic term, zero for a straight line. Many colorimetric assays
    # bend as the reagent is used up -- BCA and ELISA notoriously -- and a
    # straight line through a bending series is wrong in the middle as well as
    # at the top. Kept as one extra coefficient rather than a separate class
    # so every existing caller that reads `slope` and `intercept` still works:
    # with curvature at zero the arithmetic below is exactly what it was.
    curvature: float = 0.0

    @property
    def n(self) -> int:
        return len(self.standards)

    @property
    def model(self) -> str:
        return "quadratic" if self.curvature else "linear"

    def absorbance_at(self, concentration: float) -> float:
        """What the curve predicts at a concentration."""
        return (self.curvature * concentration ** 2
                + self.slope * concentration + self.intercept)

    @property
    def rises_throughout(self) -> bool:
        """Whether the curve climbs across the whole span of the standards.

        A curve that turns over inside its own range cannot be inverted: two
        concentrations give the same absorbance and there is no saying which
        one a sample had. A straight line with a positive slope always
        qualifies; a quadratic only does while its vertex stays outside.
        """
        if self.slope <= 0:
            return False
        if not self.curvature:
            return True
        top = max(s.concentration for s in self.standards)
        # The derivative, 2*curvature*c + slope, is monotonic in c, so
        # checking both ends of the range settles it.
        return (self.slope > 0
                and 2 * self.curvature * top + self.slope > 0)

    @property
    def top(self) -> float:
        """The highest absorbance the curve has evidence for."""
        return max(s.absorbance for s in self.standards)

    @property
    def bottom(self) -> float:
        return min(s.absorbance for s in self.standards)

    @property
    def top_concentration(self) -> float:
        return max(s.concentration for s in self.standards)

    @property
    def usable(self) -> bool:
        """Whether a concentration read off this curve means anything.

        A bad r-squared does not make the curve unusable on its own -- it makes
        it worth a second look, which is what the note is for. A curve running
        the wrong way is a different matter: it cannot be inverted into
        anything sensible, so nothing should be read off it.
        """
        return self.rises_throughout and not any(
            n.code in ("slope", "duplicate") for n in self.notes)

    def residual(self, standard: Standard) -> float:
        """How far one standard sits from the curve, in absorbance."""
        return standard.absorbance - self.absorbance_at(standard.concentration)

    def worst_residual(self) -> float:
        """The largest distance any standard sits from the line, in absorbance.

        Reported alongside r-squared because it catches what r-squared misses:
        one point in the wrong place, and a top standard that has started to
        saturate.
        """
        return max(abs(self.residual(s)) for s in self.standards)

    def concentration_for(self, absorbance: float) -> float:
        """Invert the curve. Caller checks `usable` first."""
        if not self.rises_throughout:
            raise CurveError(
                "the curve does not rise with concentration, so it cannot be "
                "inverted; check the standards and the wavelength")
        if not self.curvature:
            return (absorbance - self.intercept) / self.slope

        # curvature*c^2 + slope*c + (intercept - absorbance) = 0.
        c = self.intercept - absorbance
        discriminant = self.slope ** 2 - 4 * self.curvature * c
        if discriminant < 0:
            # Off the end of a curve that turns over beyond the standards:
            # no concentration gives this absorbance. Answer with the vertex,
            # the furthest the curve goes, and let the range notes say the
            # rest -- raising here would lose a reading that is still real.
            return -self.slope / (2 * self.curvature)
        root = discriminant ** 0.5
        # Both roots, then the one on the rising branch: the standards run
        # from zero upwards, so that is the root nearer zero for a curve that
        # bends down and the larger one for a curve that bends up.
        first = (-self.slope + root) / (2 * self.curvature)
        second = (-self.slope - root) / (2 * self.curvature)
        vertex = -self.slope / (2 * self.curvature)
        inside = [r for r in (first, second)
                  if (r <= vertex if self.curvature < 0 else r >= vertex)]
        return min(inside, key=abs) if inside else min(first, second, key=abs)


@dataclass
class CurveResult:
    """One well that was read.

    `concentration` is None when there was no usable curve to read it
    against. The absorbance is still a measurement and still worth keeping --
    Gen5 will happily read a plate with no blank and no standards at all, and
    refusing to is an obstruction rather than a safeguard. What must never
    happen is a concentration derived from a curve that does not support it,
    which is why this is None rather than a number with a warning attached.
    """

    well: str
    name: str
    absorbance: float
    concentration: float | None
    unit: str
    # How this reading was taken. A batch can hold reads at different
    # wavelengths -- the same plate at 490 and then at 530 -- and without
    # these a row is indistinguishable from the same well read differently.
    # The workbook used to name only the last wavelength in its footer, which
    # did not merely omit the others: it said the wrong one about most rows.
    wavelength: int = DEFAULT_NM
    reference_nm: int | None = None
    read_number: int = 0
    raw: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def in_range(self) -> bool:
        return not any(n.code in ("above_range", "below_range")
                       for n in self.notes)


def mean(values) -> float:
    values = list(values)
    if not values:
        raise CurveError("no values to average")
    return sum(values) / len(values)


def corrected(readings: dict, wavelength: int,
              reference_nm: int | None = None) -> float:
    """One well's absorbance at `wavelength`, less the reference if in use."""
    if wavelength not in readings:
        raise CurveError(f"no reading at {wavelength} nm")
    value = readings[wavelength]
    if reference_nm is not None:
        if reference_nm not in readings:
            raise CurveError(
                f"the reference at {reference_nm} nm was asked for but not read")
        value -= readings[reference_nm]
    return value


# A quadratic needs three coefficients, so three standards would fit one
# exactly and say nothing about whether the bend is real. Four leaves a single
# degree of freedom -- but the check that a bend is not just one bad standard
# works by setting the worst standard aside and asking the rest, and four
# minus one is three again. So five.
MIN_STANDARDS_FOR_CURVATURE = 5


def _r_squared(xs, ys, predict) -> float:
    """How much of the spread in y the model accounts for."""
    y_bar = mean(ys)
    syy = sum((y - y_bar) ** 2 for y in ys)
    if syy == 0:
        # Every standard gave the same absorbance. r-squared is 0/0, and the
        # honest answer is that the curve says nothing, not that it is perfect.
        return 0.0
    residuals = sum((y - predict(x)) ** 2 for x, y in zip(xs, ys))
    return 1.0 - residuals / syy


def _adjusted(r_squared: float, n: int, coefficients: int) -> float:
    """r-squared with a price for each coefficient spent.

    Plain r-squared can only go up when a term is added, so it always prefers
    the curve and would bend every straight line it was given. This is what
    makes the comparison in `fit_standards` a fair one.
    """
    degrees = n - coefficients
    if degrees <= 0:
        return float("-inf")
    return 1.0 - (1.0 - r_squared) * (n - 1) / degrees


def _curvature_survives_dropping_the_worst(xs, ys, slope, intercept) -> bool:
    """Whether the bend is still there once the worst standard is set aside.

    A quadratic has enough freedom to swallow a single mis-pipetted standard,
    bending the curve through it and reporting no outlier at all -- which
    would turn a caught error into a silent one. That is the real hazard of
    offering a second model, and this is the guard against it.

    The question it asks is simple: drop the standard furthest from the
    straight line, and do the remaining points still prefer a curve? A genuine
    saturating series does, because every point is in on the bend. One bad
    standard does not, because what is left is a line again.
    """
    worst = max(range(len(xs)),
                key=lambda i: abs(ys[i] - (slope * xs[i] + intercept)))
    rest_x = [x for i, x in enumerate(xs) if i != worst]
    rest_y = [y for i, y in enumerate(ys) if i != worst]

    x_bar, y_bar = mean(rest_x), mean(rest_y)
    sxx = sum((x - x_bar) ** 2 for x in rest_x)
    if sxx == 0:
        return False
    sxy = sum((x - x_bar) * (y - y_bar) for x, y in zip(rest_x, rest_y))
    rest_slope = sxy / sxx
    rest_intercept = y_bar - rest_slope * x_bar
    linear_r2 = _r_squared(rest_x, rest_y,
                           lambda x: rest_slope * x + rest_intercept)

    coefficients = _quadratic_coefficients(rest_x, rest_y)
    if coefficients is None:
        return False
    a2, a1, a0 = coefficients
    bent_r2 = _r_squared(rest_x, rest_y, lambda x: a2 * x * x + a1 * x + a0)
    n = len(rest_x)
    return _adjusted(bent_r2, n, 3) > _adjusted(linear_r2, n, 2)


def _quadratic_coefficients(xs, ys):
    """Least squares for a*x^2 + b*x + c, or None if the points cannot say.

    Solves the three normal equations directly, with partial pivoting. No
    numpy: this program carries no dependency it can avoid, and a 3x3 system
    does not need one.
    """
    powers = [sum(x ** k for x in xs) for k in range(5)]
    matrix = [
        [powers[4], powers[3], powers[2], sum(x * x * y for x, y in zip(xs, ys))],
        [powers[3], powers[2], powers[1], sum(x * y for x, y in zip(xs, ys))],
        [powers[2], powers[1], powers[0], sum(ys)],
    ]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(matrix[r][col]))
        if abs(matrix[pivot][col]) < 1e-18:
            return None             # the standards do not pin a parabola down
        matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        for row in range(3):
            if row == col:
                continue
            factor = matrix[row][col] / matrix[col][col]
            for k in range(col, 4):
                matrix[row][k] -= factor * matrix[col][k]
    return tuple(matrix[i][3] / matrix[i][i] for i in range(3))


def fit_standards(standards, unit: str = DEFAULT_UNIT) -> Fit:
    """Least-squares line through the standards, with its own misgivings.

    Fitted with an intercept rather than forced through the origin. The
    reagent blank has already been subtracted, so in principle the line should
    pass through zero -- but forcing it there hides exactly the information
    that says it does not, which is usually a blank that was not representative
    of what the sample wells contain.
    """
    standards = tuple(standards)
    if len(standards) < MIN_STANDARDS:
        raise CurveError(
            f"a standard curve needs at least {MIN_STANDARDS} standards; "
            f"{len(standards)} given")

    notes = []
    xs = [s.concentration for s in standards]
    ys = [s.absorbance for s in standards]

    x_bar, y_bar = mean(xs), mean(ys)
    sxx = sum((x - x_bar) ** 2 for x in xs)
    if sxx == 0:
        # Every standard at the same concentration: no line exists. Returned
        # rather than raised so the screen can show the curve as unusable and
        # say why, instead of the program stopping.
        return Fit(slope=0.0, intercept=y_bar, r_squared=0.0,
                   standards=standards, unit=unit,
                   notes=(note("duplicate"),))

    sxy = sum((x - x_bar) * (y - y_bar) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = y_bar - slope * x_bar
    curvature = 0.0
    r_squared = _r_squared(xs, ys, lambda x: slope * x + intercept)

    # Should this be a curve instead? Only on evidence. The quadratic has to
    # earn its extra coefficient on adjusted r-squared, which charges it for
    # the privilege, and it has to climb all the way across the standards --
    # one that turns over inside its own range cannot be read backwards at
    # all. Otherwise the straight line stands, which is what the great
    # majority of assays want.
    if len(standards) >= MIN_STANDARDS_FOR_CURVATURE:
        coefficients = _quadratic_coefficients(xs, ys)
        if coefficients is not None:
            a2, a1, a0 = coefficients
            bent = Fit(slope=a1, intercept=a0, r_squared=0.0,
                       standards=standards, unit=unit, curvature=a2)
            bent_r2 = _r_squared(xs, ys, bent.absorbance_at)
            if (bent.rises_throughout
                    and _adjusted(bent_r2, len(standards), 3)
                    > _adjusted(r_squared, len(standards), 2)
                    and _curvature_survives_dropping_the_worst(
                        xs, ys, slope, intercept)):
                slope, intercept, curvature = a1, a0, a2
                r_squared = bent_r2
                notes.append(note("curved"))

    fit = Fit(slope=slope, intercept=intercept, r_squared=r_squared,
              standards=standards, unit=unit, curvature=curvature)

    if not fit.rises_throughout:
        notes.append(note("slope"))
    else:
        if r_squared < R_SQUARED_MIN:
            notes.append(note("r_squared", r_squared=r_squared,
                              limit=R_SQUARED_MIN))
        if len(standards) < THIN_STANDARDS:
            notes.append(note("thin", n=len(standards)))

        # Name a single badly placed standard, measured against the absorbance
        # range the curve actually spans rather than against a fixed figure:
        # 0.01 AU off a curve spanning 0.05 is a different matter from 0.01 off
        # one spanning 1.5.
        span = fit.top - fit.bottom
        if span > 0:
            worst = max(standards, key=lambda s: abs(fit.residual(s)))
            if abs(fit.residual(worst)) / span > RESIDUAL_LIMIT:
                notes.append(note("outlier", well=worst.well,
                                  concentration=worst.concentration,
                                  unit=unit))

    return Fit(slope=slope, intercept=intercept, r_squared=r_squared,
               standards=standards, unit=unit, curvature=curvature,
               notes=tuple(notes))


def read_against(
    well: str,
    readings: dict,
    fit: Fit | None = None,
    wavelength: int = DEFAULT_NM,
    reference_nm: int | None = None,
    blank: float = 0.0,
    name: str = "",
    unit: str = DEFAULT_UNIT,
) -> CurveResult:
    """One well's reading, as a concentration if a curve supports it.

    With `fit=None`, or a fit that is not usable, this returns the absorbance
    and no concentration. That is a plain plate read, which is what the
    instrument does and what Gen5 offers before any data reduction is
    configured: blanks and standards are how you turn absorbance into
    something else, not a toll to be paid before measuring at all.

    `blank` is likewise optional. Passing 0.0 means nothing is subtracted,
    and the absorbance is raw.
    """
    absorbance = corrected(readings, wavelength, reference_nm) - blank
    notes = []

    if fit is None or not fit.usable:
        return CurveResult(
            well=well, name=name, absorbance=absorbance,
            concentration=None, unit=unit,
            wavelength=wavelength, reference_nm=reference_nm,
            raw=dict(readings), notes=notes,
        )

    concentration = fit.concentration_for(absorbance)

    if absorbance > fit.top:
        notes.append(note("above_range", absorbance=absorbance, top=fit.top))
    elif absorbance < fit.bottom:
        notes.append(note("below_range", absorbance=absorbance))

    if concentration < 0:
        notes.append(note("negative"))

    return CurveResult(
        well=well, name=name, absorbance=absorbance,
        concentration=concentration, unit=fit.unit,
        wavelength=wavelength, reference_nm=reference_nm,
        raw=dict(readings), notes=notes,
    )


def peak_wavelength(readings: dict, candidates=SCAN_NM) -> int:
    """Which of the scanned wavelengths absorbed most.

    Used after a scan read to say where this reagent batch's product actually
    peaks, rather than inheriting a figure from a paper. The answer is only as
    fine as the scan's spacing, and a peak landing on the first or last point
    means the real one is probably outside the range that was scanned.
    """
    available = [nm for nm in candidates if nm in readings]
    if not available:
        raise CurveError("none of the scanned wavelengths were read")
    return max(available, key=lambda nm: readings[nm])
