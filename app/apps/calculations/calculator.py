from __future__ import annotations

from dataclasses import dataclass
import datetime
from decimal import Decimal
from numbers import Number
from typing import TYPE_CHECKING, Final, Iterable, Literal, TypeAlias, TypedDict, cast
from django.db.models import Q
from apps.kengetallen.models import (
    AlgemeenKengetal,
    BuurtcodeWarmteprogramma,
    CollectieveRuimteBinnen,
    CollectieveRuimteBuiten,
    CollectieveRuimteTuin,
    EliminatieKengetal,
    GelijktijdigheidCV,
    MultiCriteriaAnalyseKengetal,
    ScenarioKeuze,
    StadsverwarmingEenheid,
    StadsverwarmingInterval,
    StadsverwarmingKengetal,
    StadsverwarmingKlantType,
    StadsverwarmingProductType,
    StadsverwarmingVermogenBerekenenOp,
    McdaHoofdcriterium,
    McdaSubcriterium,
    Warmteprogramma,
)

if TYPE_CHECKING:
    from apps.systemen.models import Hoofdsysteem

from .models import Conversie, GebruikersInvoer, HuidigSysteemChoices

EnergieTypeValue = Literal["tapwater", "cv", "gkw"]


MultiCriteriaAnalyseSortKey: TypeAlias = tuple[bool, Decimal, str]


class Ruimtevraag(TypedDict):
    installatieruimte_in_woning: Decimal
    installatieruimte_in_gebouw: Decimal
    installatieruimte_buiten: Decimal


class MultiCriteriaAnalyseRow(TypedDict):
    naam: str
    beschrijving: str
    beschrijving_url: str
    beschrijving_url_title: str
    warmteprogramma_tekst: str
    isolatie_popup: bool
    past_in_tuin: bool | None
    omgevingsvergunning: str
    tco: float
    score: float
    kosten_per_woning_per_jaar: float
    kosten_per_woning_per_jaar_laag: float
    kosten_per_woning_per_jaar_hoog: float
    ruimtevraag: Ruimtevraag
    is_mogelijk: bool
    redenen_niet_mogelijk: list[str]
    redenen_score: list[str]


@dataclass(frozen=True, slots=True)
class Metrics:
    tco: Decimal
    elektrisch_vermogen: Decimal
    ruimte_in_woning: Decimal
    collectieve_ruimte_binnen_benodigd: Decimal
    collectieve_ruimte_buiten_benodigd: Decimal
    collectieve_ruimte_tuin_benodigd: Decimal
    huidig_systeem: Decimal
    vloerverwarming: Decimal
    verbruikt_elektriciteit: bool = True


@dataclass(frozen=True, slots=True)
class Weights:
    weging_tco: Decimal
    weging_vermogen: Decimal
    weging_ruimtebeslag: Decimal
    weging_aanpassing: Decimal
    weging_ruimtebeslag_woning: Decimal
    weging_ruimtebeslag_collectief_binnen: Decimal
    weging_ruimtebeslag_collectief_buiten: Decimal
    weging_aanpassing_systeem: Decimal
    weging_aanpassing_vloerverwarming: Decimal


SCORE_MULTIPLIER: Final[Decimal] = Decimal("10")


@dataclass(frozen=True, slots=True)
class ScoreComponent:
    hoofdcriterium: str
    subcriterium: str
    weging_hoofdcriterium: Decimal
    weging_subcriterium: Decimal
    # genormaliseerd × weging_subcriterium × weging_hoofdcriterium
    bijdrage: Decimal

    @property
    def gewicht(self) -> Decimal:
        return self.weging_hoofdcriterium * self.weging_subcriterium

    @property
    def punten(self) -> Decimal:
        return self.bijdrage * SCORE_MULTIPLIER

    @property
    def max_punten(self) -> Decimal:
        return self.gewicht * SCORE_MULTIPLIER


@dataclass(frozen=True, slots=True)
class ScoreBreakdown:
    componenten: tuple[ScoreComponent, ...]

    @property
    def totaal(self) -> Decimal:
        return sum((c.bijdrage for c in self.componenten), Decimal("0")) * (
            SCORE_MULTIPLIER
        )


@dataclass(frozen=True, slots=True)
class MultiCriteriaAnalyseToelichting:
    rows: list[MultiCriteriaAnalyseRow]
    score_breakdown_by_hoofdsysteem_naam: dict[str, ScoreBreakdown]


@dataclass(frozen=True, slots=True)
class PreparedRowsAndMetrics:
    rows: list[MultiCriteriaAnalyseRow]
    metrics_by_hoofdsysteem_naam: dict[str, Metrics]


def _build_ruimtevraag(*, metrics: Metrics) -> Ruimtevraag:
    return {
        "installatieruimte_in_woning": Decimal(metrics.ruimte_in_woning),
        "installatieruimte_in_gebouw": Decimal(
            round(metrics.collectieve_ruimte_binnen_benodigd)
        ),
        "installatieruimte_buiten": Decimal(metrics.collectieve_ruimte_buiten_benodigd),
    }


@dataclass(frozen=True, slots=True)
class MetricLists:
    tco: list[Decimal]
    elektrisch_vermogen: list[Decimal]
    ruimte_in_woning: list[Decimal]
    collectieve_ruimte_binnen_benodigd: list[Decimal]
    collectieve_ruimte_buiten_benodigd: list[Decimal]
    huidig_systeem: list[Decimal]
    vloerverwarming: list[Decimal]


@dataclass(frozen=True, slots=True)
class WarmteprogrammaMatchContext:
    categorie: str
    passende_hoofdsysteem_namen: frozenset[str]


class RedenenScoreMessages:
    # TCO
    TCO_BEST: Final[str] = "Deze oplossing is goedkoper dan gemiddeld."
    TCO_AVERAGE: Final[str] = "Deze oplossing heeft gemiddelde kosten."
    TCO_WORST: Final[str] = "Deze oplossing is duurder dan gemiddeld."

    # Elektrisch vermogen
    ELEKTRISCH_BEST: Final[str] = (
        "Deze oplossing heeft een lage hoeveelheid stroom nodig."
    )
    ELEKTRISCH_AVERAGE: Final[str] = (
        "Deze oplossing heeft een gemiddelde hoeveelheid stroom nodig."
    )
    ELEKTRISCH_WORST: Final[str] = (
        "Deze oplossing heeft veel extra stroom nodig. Mogelijk moet de elektriciteitsaansluiting hiervoor worden verzwaard. Vanwege netcongestie is dit vaak niet mogelijk."
    )
    ELEKTRISCH_GEEN: Final[str] = "Deze oplossing verbruikt bijna geen stroom."

    # Ruimte
    RUIMTE_BEST: Final[str] = "Deze oplossing neemt weining ruimte in."
    RUIMTE_AVERAGE: Final[str] = "Deze oplossing neemt gemiddeld ruimte in."
    RUIMTE_WORST: Final[str] = "Deze oplossing neemt veel ruimte in."

    # Aanpassingen
    AANPASSING_BEST: Final[str] = (
        "Er zijn weinig gebouwaanpassingen nodig voor deze oplossing."
    )
    AANPASSING_AVERAGE: Final[str] = (
        "Er zijn gebouwaanpassingen nodig voor deze oplossing."
    )
    AANPASSING_WORST: Final[str] = (
        "Er zijn veel gebouwaanpassingen nodig voor deze oplossing."
    )

    TCO_ALL: Final[tuple[str, str, str]] = (TCO_BEST, TCO_AVERAGE, TCO_WORST)
    ELEKTRISCH_ALL: Final[tuple[str, str, str, str]] = (
        ELEKTRISCH_BEST,
        ELEKTRISCH_AVERAGE,
        ELEKTRISCH_WORST,
        ELEKTRISCH_GEEN,
    )
    RUIMTE_ALL: Final[tuple[str, str, str]] = (
        RUIMTE_BEST,
        RUIMTE_AVERAGE,
        RUIMTE_WORST,
    )
    AANPASSING_ALL: Final[tuple[str, str, str]] = (
        AANPASSING_BEST,
        AANPASSING_AVERAGE,
        AANPASSING_WORST,
    )


class EnergieType:
    TAP: Final[EnergieTypeValue] = "tapwater"
    CV: Final[EnergieTypeValue] = "cv"
    GKW: Final[EnergieTypeValue] = "gkw"


@dataclass(frozen=True)
class EnergieCalculationResult:
    energie_type: EnergieTypeValue
    scenario: str
    vermogen_warmte_kw_per_woning: Decimal
    vermogen_warmte_kw_per_vve: Decimal
    gas_m3_per_year: Decimal
    capaciteit_warmte_kwh_per_year_per_woning: Decimal
    capaciteit_warmte_gj_per_year_per_woning: Decimal
    woning_type: str | None = None
    vermogen_cv: Decimal | None = None


@dataclass(frozen=True)
class EnergieCalculatorFullResult:
    results: list[EnergieCalculationResult]
    by_scenario: dict[str, dict[EnergieTypeValue, EnergieCalculationResult]]


@dataclass(frozen=True, slots=True)
class StadsverwarmingKengetalCalculationResult:
    scenario: str
    kengetal_id: int

    klanttype: StadsverwarmingKlantType
    producttype: StadsverwarmingProductType
    kostetype: str
    eenheid: StadsverwarmingEenheid
    interval: str
    vermogen_berekenen_op: StadsverwarmingVermogenBerekenenOp | None

    kw_min: Decimal | None
    kw_max: Decimal | None
    positieve_factor: Decimal
    negatieve_factor: Decimal

    vermogen_cv_vve: Decimal
    vermogen_tap_vve: Decimal
    vermogen_koude_vve: Decimal
    te_berekenen_vermogen: Decimal | None

    is_tussen_min_max: bool
    is_boven_max: bool

    waarde_vast: Decimal
    waarde_geclassificeerd: Decimal
    waarde_variabel: Decimal

    factor_naar_jaar: Decimal
    factor_collectief: Decimal

    stadsverwarming_kosten_totaal: Decimal
    stadsverwarming_kosten_particulier_warmte: Decimal
    stadsverwarming_kosten_particulier_koude: Decimal
    stadsverwarming_kosten_zakelijk_warmte: Decimal
    stadsverwarming_kosten_zakelijk_warmte_koude: Decimal


@dataclass(frozen=True, slots=True)
class StadsverwarmingScenarioKostenTotals:
    stadsverwarming_kosten_particulier_warmte: Decimal
    stadsverwarming_kosten_particulier_koude: Decimal
    stadsverwarming_kosten_zakelijk_warmte: Decimal
    stadsverwarming_kosten_zakelijk_warmte_koude: Decimal


@dataclass(frozen=True, slots=True)
class StadsverwarmingCalculatorFullResult:
    results: list[StadsverwarmingKengetalCalculationResult]
    by_scenario: dict[str, list[StadsverwarmingKengetalCalculationResult]]
    kosten_totals_by_scenario: dict[str, StadsverwarmingScenarioKostenTotals]


@dataclass(frozen=True, slots=True)
class WarmtenetCalculatorResult:
    categorie: str
    warmtenet_start: int | None
    warmtenet_stop: int | None
    warmtenet_mogelijk: bool


class EnergieCalculator:
    def calculate(
        self,
        calculation_input: GebruikersInvoer,
        *,
        scenarios: Iterable[ScenarioKeuze] = (
            ScenarioKeuze.LAAG,
            ScenarioKeuze.MIDDEN,
            ScenarioKeuze.HOOG,
        ),
        energie_types: Iterable[EnergieTypeValue] = (
            EnergieType.TAP,
            EnergieType.CV,
            EnergieType.GKW,
        ),
    ) -> EnergieCalculatorFullResult:
        conversie_m3gas_naar_kwh = Conversie.objects.get(naam="m3gas_naar_kwh").waarde
        conversie_kwh_naar_gj = Conversie.objects.get(naam="kwh_naar_gj").waarde

        results: list[EnergieCalculationResult] = []
        by_scenario: dict[str, dict[EnergieTypeValue, EnergieCalculationResult]] = {}

        for scenario in scenarios:
            scenario_key = str(scenario)
            by_scenario[scenario_key] = {}

            for energie_type in energie_types:
                single = self._calculate_single(
                    energie_type,
                    scenario,
                    calculation_input,
                    conversie_m3gas_naar_kwh=conversie_m3gas_naar_kwh,
                    conversie_kwh_naar_gj=conversie_kwh_naar_gj,
                )
                results.append(single)
                by_scenario[scenario_key][energie_type] = single

        return EnergieCalculatorFullResult(results=results, by_scenario=by_scenario)

    def _calculate_single(
        self,
        energie_type: EnergieTypeValue,
        scenario: ScenarioKeuze,
        calculation_input: GebruikersInvoer,
        *,
        conversie_m3gas_naar_kwh: Decimal,
        conversie_kwh_naar_gj: Decimal,
    ) -> EnergieCalculationResult:
        if energie_type == EnergieType.TAP:
            result = self._calculate_tap(
                scenario,
                calculation_input,
                conversie_m3gas_naar_kwh=conversie_m3gas_naar_kwh,
                conversie_kwh_naar_gj=conversie_kwh_naar_gj,
            )
        elif energie_type == EnergieType.CV:
            result = self._calculate_cv(
                scenario,
                calculation_input,
                conversie_m3gas_naar_kwh=conversie_m3gas_naar_kwh,
                conversie_kwh_naar_gj=conversie_kwh_naar_gj,
            )
        else:
            result = self._calculate_gkw(
                scenario,
                conversie_kwh_naar_gj=conversie_kwh_naar_gj,
                calculation_input=calculation_input,
            )

        vermogen_warmte_kw_per_woning = result["vermogen_warmte_kw_per_woning"]
        woning_type = result.get("woning_type")
        vermogen_cv = result.get("vermogen_cv")
        return EnergieCalculationResult(
            energie_type=energie_type,
            scenario=str(scenario),
            vermogen_warmte_kw_per_woning=vermogen_warmte_kw_per_woning,
            vermogen_warmte_kw_per_vve=vermogen_warmte_kw_per_woning
            * calculation_input.aantal_woningen,
            gas_m3_per_year=result["gas_m3_per_year"],
            capaciteit_warmte_kwh_per_year_per_woning=result[
                "capaciteit_warmte_kwh_per_year_per_woning"
            ],
            capaciteit_warmte_gj_per_year_per_woning=result[
                "capaciteit_warmte_gj_per_year_per_woning"
            ],
            woning_type=None if woning_type is None else str(woning_type),
            vermogen_cv=None if vermogen_cv is None else self._to_decimal(vermogen_cv),
        )

    def _calculate_tap(
        self,
        scenario: ScenarioKeuze,
        calculation_input: GebruikersInvoer,
        *,
        conversie_m3gas_naar_kwh: Decimal,
        conversie_kwh_naar_gj: Decimal,
    ):
        kengetallen = self._get_kengetallen(
            scenario,
            [
                "warmtevraag_tap",
                "percentage_ruimteverwarming",
                "rendement_gasketel",
                "gasvraag_koken",
            ],
        )

        warmtevraag_kw_per_woning = kengetallen["warmtevraag_tap"]
        percentage_ruimteverwarming = kengetallen["percentage_ruimteverwarming"]
        rendement_gasketel = kengetallen["rendement_gasketel"]

        vermogen_warmte_kw_per_woning = (
            warmtevraag_kw_per_woning
            / Decimal(calculation_input.aantal_woningen).sqrt()
        )

        tapwater_factor = (
            Decimal("1") if calculation_input.tapwater_op_gas else Decimal("0")
        )
        gasverbruik_vve_totaal = self._to_decimal(
            calculation_input.gasverbruik_vve_totaal
        )
        gasverbruik_minus_gasvraag = (
            gasverbruik_vve_totaal - kengetallen["gasvraag_koken"]
            if calculation_input.koken_op_gas
            else gasverbruik_vve_totaal
        )
        gas_m3_per_year = (
            tapwater_factor
            * (Decimal("1") - percentage_ruimteverwarming)
            * gasverbruik_minus_gasvraag
        )

        capaciteit_kwh, capaciteit_gj = self._calculate_capaciteit_warmte_gj(
            gas_m3_per_year=gas_m3_per_year,
            rendement_gasketel=rendement_gasketel,
            conversie_m3gas_naar_kwh=conversie_m3gas_naar_kwh,
            conversie_kwh_naar_gj=conversie_kwh_naar_gj,
            aantal_woningen=calculation_input.aantal_woningen,
        )
        return {
            "vermogen_warmte_kw_per_woning": vermogen_warmte_kw_per_woning,
            "gas_m3_per_year": gas_m3_per_year,
            "capaciteit_warmte_kwh_per_year_per_woning": capaciteit_kwh,
            "capaciteit_warmte_gj_per_year_per_woning": capaciteit_gj,
        }

    def _calculate_cv(
        self,
        scenario: ScenarioKeuze,
        calculation_input: GebruikersInvoer,
        *,
        conversie_m3gas_naar_kwh: Decimal,
        conversie_kwh_naar_gj: Decimal,
    ):
        kengetallen = self._get_kengetallen(
            scenario,
            [
                "percentage_ruimteverwarming",
                "rendement_gasketel",
                "gasvraag_koken",
                "vermogen_cv_max",
                "vermogen_cv_matig",
                "vermogen_cv_versterkt",
                "vermogen_cv_min",
            ],
        )

        percentage_ruimteverwarming = kengetallen["percentage_ruimteverwarming"]
        rendement_gasketel = kengetallen["rendement_gasketel"]
        gelijktijdigheid_cv = self._get_gelijktijdigheidcv_factor(
            aantal_woningen=calculation_input.aantal_woningen,
        )

        vermogen_cv = kengetallen["vermogen_cv_min"]
        woning_type = "Nieuwer dan 2021 (BENG)"
        if calculation_input.bouwjaar < 2000 and not calculation_input.dubbel_glas:
            woning_type = "Ouder dan 2000"
            vermogen_cv = kengetallen["vermogen_cv_max"]

        elif calculation_input.wtw_aanwezig and calculation_input.bouwjaar < 2021:
            woning_type = "Nieuwer dan 2000 of voorzien van dubbel glas (met WTW)"
            vermogen_cv = kengetallen["vermogen_cv_matig"]

        elif calculation_input.bouwjaar < 2021:
            woning_type = "Nieuwer dan 2000 of voorzien van dubbel glas"
            vermogen_cv = kengetallen["vermogen_cv_versterkt"]

        vermogen_warmte_kw_per_woning = (
            vermogen_cv
            * calculation_input.bruto_vloeroppervlak
            * gelijktijdigheid_cv
            / Decimal(calculation_input.aantal_woningen)
        )

        ruimteverwarming_factor = (
            percentage_ruimteverwarming
            if calculation_input.tapwater_op_gas
            else Decimal("1")
        )
        gasverbruik_vve_totaal = self._to_decimal(
            calculation_input.gasverbruik_vve_totaal
        )
        gasverbruik_minus_gasvraag = (
            gasverbruik_vve_totaal - kengetallen["gasvraag_koken"]
            if calculation_input.koken_op_gas
            else gasverbruik_vve_totaal
        )
        gas_m3_per_year = ruimteverwarming_factor * gasverbruik_minus_gasvraag

        capaciteit_kwh, capaciteit_gj = self._calculate_capaciteit_warmte_gj(
            gas_m3_per_year=gas_m3_per_year,
            rendement_gasketel=rendement_gasketel,
            conversie_m3gas_naar_kwh=conversie_m3gas_naar_kwh,
            conversie_kwh_naar_gj=conversie_kwh_naar_gj,
            aantal_woningen=calculation_input.aantal_woningen,
        )

        return {
            "woning_type": woning_type,
            "vermogen_cv": vermogen_cv,
            "vermogen_warmte_kw_per_woning": vermogen_warmte_kw_per_woning,
            "gas_m3_per_year": gas_m3_per_year,
            "capaciteit_warmte_kwh_per_year_per_woning": capaciteit_kwh,
            "capaciteit_warmte_gj_per_year_per_woning": capaciteit_gj,
        }

    def _calculate_gkw(
        self,
        scenario: ScenarioKeuze,
        *,
        conversie_kwh_naar_gj: Decimal,
        calculation_input: GebruikersInvoer,
    ):
        kengetallen = self._get_kengetallen(
            scenario,
            [
                "warmtevraag_koude",
                "koudevraag_capaciteit",
            ],
        )
        vermogen_warmte_kw_per_woning = (
            kengetallen["warmtevraag_koude"]
            * calculation_input.bruto_vloeroppervlak
            / Decimal(calculation_input.aantal_woningen)
        )
        capaciteit_kwh = (
            kengetallen["koudevraag_capaciteit"]
            * calculation_input.bruto_vloeroppervlak
            / Decimal(calculation_input.aantal_woningen)
        )
        capaciteit_gj = capaciteit_kwh * conversie_kwh_naar_gj
        return {
            "vermogen_warmte_kw_per_woning": vermogen_warmte_kw_per_woning,
            "gas_m3_per_year": Decimal("0"),
            "capaciteit_warmte_kwh_per_year_per_woning": capaciteit_kwh,
            "capaciteit_warmte_gj_per_year_per_woning": capaciteit_gj,
        }

    def _calculate_capaciteit_warmte_gj(
        self,
        *,
        gas_m3_per_year: Decimal,
        rendement_gasketel: Decimal,
        conversie_m3gas_naar_kwh: Decimal,
        conversie_kwh_naar_gj: Decimal,
        aantal_woningen: Number,
    ) -> tuple[Decimal, Decimal]:
        capaciteit_kwh = (
            gas_m3_per_year
            * rendement_gasketel
            * conversie_m3gas_naar_kwh
            / aantal_woningen
        )
        return capaciteit_kwh, capaciteit_kwh * conversie_kwh_naar_gj

    def _to_decimal(self, value: object) -> Decimal:
        if isinstance(value, Decimal):
            return value
        if isinstance(value, int):
            return Decimal(value)
        if isinstance(value, float):
            return Decimal(str(value))
        if isinstance(value, str):
            return Decimal(value)
        return Decimal(str(value))

    def _get_kengetallen(
        self, scenario: ScenarioKeuze, names: Iterable[str]
    ) -> dict[str, Decimal]:
        requested = set(names)
        rows = (
            AlgemeenKengetal.objects.filter(scenario=scenario, naam__in=requested)
            .values_list("naam", "waarde")
            .iterator()
        )
        values = {naam: self._to_decimal(waarde) for naam, waarde in rows}
        missing = requested.difference(values.keys())
        if missing:
            raise AlgemeenKengetal.DoesNotExist(
                f"Missing AlgemeenKengetal for scenario={scenario}: {sorted(missing)}"
            )
        return values

    def _get_gelijktijdigheidcv_factor(
        self,
        *,
        aantal_woningen: int,
    ) -> Decimal:
        row = (
            GelijktijdigheidCV.objects.filter(n_min__lte=aantal_woningen)
            .filter(Q(n_max__isnull=True) | Q(n_max__gte=aantal_woningen))
            .order_by("-n_min")
            .values_list("factor", flat=True)
            .first()
        )
        if row is None:
            raise GelijktijdigheidCV.DoesNotExist(
                f"Missing GelijktijdigheidCV for aantal_woningen={aantal_woningen}"
            )
        return self._to_decimal(row)


class StadsverwarmingCalculator:
    def calculate(
        self,
        energie_calculation: EnergieCalculatorFullResult,
        aantal_woningen: int,
    ) -> StadsverwarmingCalculatorFullResult:
        jaren_tco = Conversie.objects.get(naam="jaren_tco").waarde
        conversie_md_j = Decimal("12")

        results: list[StadsverwarmingKengetalCalculationResult] = []
        by_scenario: dict[str, list[StadsverwarmingKengetalCalculationResult]] = {}
        kosten_totals_by_scenario: dict[str, StadsverwarmingScenarioKostenTotals] = {}

        kengetallen = StadsverwarmingKengetal.objects.order_by("id")
        for scenario_key, by_type in energie_calculation.by_scenario.items():
            by_scenario[scenario_key] = []

            total_particulier_warmte = Decimal("0")
            total_particulier_koude = Decimal("0")
            total_zakelijk_warmte = Decimal("0")
            total_zakelijk_warmte_koude = Decimal("0")

            vermogens = self._get_scenario_vermogens(by_type)
            for kengetal in kengetallen:
                factor_collectief = self._get_factor_collectief(
                    klanttype=kengetal.klanttype,
                    aantal_woningen=aantal_woningen,
                )
                factor_naar_jaar = self._get_factor_naar_jaar(
                    interval=kengetal.interval,
                    jaren_tco=jaren_tco,
                    conversie_md_j=conversie_md_j,
                )

                te_berekenen_vermogen = self._get_te_berekenen_vermogen(
                    vermogen_berekenen_op=kengetal.vermogen_berekenen_op,
                    vermogens=vermogens,
                )
                is_tussen_min_max, is_boven_max = self._calculate_minmax_flags(
                    te_berekenen_vermogen=te_berekenen_vermogen,
                    kw_min=kengetal.kw_min,
                    kw_max=kengetal.kw_max,
                )

                waarde_vast = self._get_waarde_vast(
                    kengetal.eenheid,
                    kengetal.positieve_factor,
                )
                waarde_geclassificeerd = self._get_waarde_geclassificeerd(
                    eenheid=kengetal.eenheid,
                    is_tussen_min_max=is_tussen_min_max,
                    positieve_factor=kengetal.positieve_factor,
                )
                waarde_variabel = self._get_waarde_variabel(
                    eenheid=kengetal.eenheid,
                    te_berekenen_vermogen=te_berekenen_vermogen,
                    is_tussen_min_max=is_tussen_min_max,
                    is_boven_max=is_boven_max,
                    kw_min=kengetal.kw_min,
                    kw_max=kengetal.kw_max,
                    positieve_factor=kengetal.positieve_factor,
                    negatieve_factor=kengetal.negatieve_factor,
                )

                kosten_totaal = self._get_kosten_totaal(
                    waarde_vast=waarde_vast,
                    waarde_variabel=waarde_variabel,
                    waarde_geclassificeerd=waarde_geclassificeerd,
                    factor_naar_jaar=factor_naar_jaar,
                    factor_collectief=factor_collectief,
                )
                (
                    kosten_particulier_warmte,
                    kosten_particulier_koude,
                    kosten_zakelijk_warmte,
                    kosten_zakelijk_warmte_koude,
                ) = self._get_kosten_for_type(
                    klanttype=kengetal.klanttype,
                    producttype=kengetal.producttype,
                    kosten_totaal=kosten_totaal,
                )

                single = StadsverwarmingKengetalCalculationResult(
                    scenario=str(scenario_key),
                    kengetal_id=kengetal.id,
                    klanttype=StadsverwarmingKlantType(kengetal.klanttype),
                    producttype=StadsverwarmingProductType(kengetal.producttype),
                    kostetype=str(kengetal.kostetype),
                    eenheid=StadsverwarmingEenheid(kengetal.eenheid),
                    interval=str(kengetal.interval),
                    vermogen_berekenen_op=(
                        None
                        if kengetal.vermogen_berekenen_op is None
                        else StadsverwarmingVermogenBerekenenOp(
                            kengetal.vermogen_berekenen_op
                        )
                    ),
                    kw_min=kengetal.kw_min,
                    kw_max=kengetal.kw_max,
                    positieve_factor=kengetal.positieve_factor,
                    negatieve_factor=kengetal.negatieve_factor,
                    vermogen_cv_vve=vermogens[EnergieType.CV],
                    vermogen_tap_vve=vermogens[EnergieType.TAP],
                    vermogen_koude_vve=vermogens[EnergieType.GKW],
                    te_berekenen_vermogen=te_berekenen_vermogen,
                    is_tussen_min_max=is_tussen_min_max,
                    is_boven_max=is_boven_max,
                    waarde_vast=waarde_vast,
                    waarde_geclassificeerd=waarde_geclassificeerd,
                    waarde_variabel=waarde_variabel,
                    factor_naar_jaar=factor_naar_jaar,
                    factor_collectief=factor_collectief,
                    stadsverwarming_kosten_totaal=kosten_totaal,
                    stadsverwarming_kosten_particulier_warmte=kosten_particulier_warmte,
                    stadsverwarming_kosten_particulier_koude=kosten_particulier_koude,
                    stadsverwarming_kosten_zakelijk_warmte=kosten_zakelijk_warmte,
                    stadsverwarming_kosten_zakelijk_warmte_koude=kosten_zakelijk_warmte_koude,
                )

                results.append(single)
                by_scenario[scenario_key].append(single)

                total_particulier_warmte += (
                    single.stadsverwarming_kosten_particulier_warmte
                )
                total_particulier_koude += (
                    single.stadsverwarming_kosten_particulier_koude
                )
                total_zakelijk_warmte += single.stadsverwarming_kosten_zakelijk_warmte
                total_zakelijk_warmte_koude += (
                    single.stadsverwarming_kosten_zakelijk_warmte_koude
                )

            kosten_totals_by_scenario[scenario_key] = (
                StadsverwarmingScenarioKostenTotals(
                    stadsverwarming_kosten_particulier_warmte=total_particulier_warmte,
                    stadsverwarming_kosten_particulier_koude=total_particulier_koude,
                    stadsverwarming_kosten_zakelijk_warmte=total_zakelijk_warmte,
                    stadsverwarming_kosten_zakelijk_warmte_koude=total_zakelijk_warmte_koude,
                )
            )

        return StadsverwarmingCalculatorFullResult(
            results=results,
            by_scenario=by_scenario,
            kosten_totals_by_scenario=kosten_totals_by_scenario,
        )

    def _get_scenario_vermogens(
        self,
        by_type: dict[EnergieTypeValue, EnergieCalculationResult],
    ) -> dict[EnergieTypeValue, Decimal]:
        return {
            EnergieType.CV: by_type[EnergieType.CV].vermogen_warmte_kw_per_vve,
            EnergieType.TAP: by_type[EnergieType.TAP].vermogen_warmte_kw_per_vve,
            EnergieType.GKW: by_type[EnergieType.GKW].vermogen_warmte_kw_per_vve,
        }

    def _get_factor_collectief(
        self, *, klanttype: str, aantal_woningen: int
    ) -> Decimal:
        if klanttype == StadsverwarmingKlantType.ZAKELIJK:
            return Decimal("1") / Decimal(aantal_woningen)
        return Decimal("1")

    def _get_factor_naar_jaar(
        self,
        interval: str,
        jaren_tco: Decimal,
        conversie_md_j: Decimal,
    ) -> Decimal:
        if interval == StadsverwarmingInterval.EENMALIG:
            return Decimal("1") / jaren_tco
        if interval == StadsverwarmingInterval.MAANDELIJKS:
            return conversie_md_j
        return Decimal("1")

    def _get_te_berekenen_vermogen(
        self,
        vermogen_berekenen_op: str | None,
        vermogens: dict[EnergieTypeValue, Decimal],
    ) -> Decimal | None:
        if vermogen_berekenen_op == StadsverwarmingVermogenBerekenenOp.WARMTE:
            return vermogens[EnergieType.CV] + vermogens[EnergieType.TAP]
        if vermogen_berekenen_op == StadsverwarmingVermogenBerekenenOp.KOUDE:
            return vermogens[EnergieType.GKW]
        return None

    def _calculate_minmax_flags(
        self,
        te_berekenen_vermogen: Decimal | None,
        kw_min: Decimal | None,
        kw_max: Decimal | None,
    ) -> tuple[bool, bool]:
        if te_berekenen_vermogen is None:
            return False, False

        min_val = kw_min if kw_min is not None else Decimal("-Infinity")
        max_val = kw_max if kw_max is not None else Decimal("Infinity")

        is_boven_max = te_berekenen_vermogen >= max_val
        is_tussen_min_max = min_val <= te_berekenen_vermogen < max_val
        return is_tussen_min_max, is_boven_max

    def _get_waarde_vast(self, eenheid: str, positieve_factor: Decimal) -> Decimal:
        return (
            positieve_factor if eenheid == StadsverwarmingEenheid.VAST else Decimal("0")
        )

    def _get_waarde_geclassificeerd(
        self,
        eenheid: str,
        is_tussen_min_max: bool,
        positieve_factor: Decimal,
    ) -> Decimal:
        if eenheid == StadsverwarmingEenheid.GECLASSIFICEERD and is_tussen_min_max:
            return positieve_factor
        return Decimal("0")

    def _get_waarde_variabel(
        self,
        eenheid: str,
        te_berekenen_vermogen: Decimal | None,
        is_tussen_min_max: bool,
        is_boven_max: bool,
        kw_min: Decimal | None,
        kw_max: Decimal | None,
        positieve_factor: Decimal,
        negatieve_factor: Decimal,
    ) -> Decimal:
        if eenheid != StadsverwarmingEenheid.VARIABEL or te_berekenen_vermogen is None:
            return Decimal("0")

        if negatieve_factor > 0 and is_tussen_min_max:
            return (te_berekenen_vermogen - kw_min) * (
                positieve_factor - (negatieve_factor * te_berekenen_vermogen)
            )
        if negatieve_factor > 0 and is_boven_max and kw_max is not None:
            return (kw_max - kw_min) * (
                positieve_factor - (negatieve_factor * (kw_max - kw_min))
            )
        if negatieve_factor == 0 and is_tussen_min_max:
            return (te_berekenen_vermogen - kw_min) * positieve_factor
        if negatieve_factor == 0 and is_boven_max and kw_max is not None:
            return (kw_max - kw_min) * positieve_factor

        return Decimal("0")

    def _get_kosten_totaal(
        self,
        *,
        waarde_vast: Decimal,
        waarde_variabel: Decimal,
        waarde_geclassificeerd: Decimal,
        factor_naar_jaar: Decimal,
        factor_collectief: Decimal,
    ) -> Decimal:
        return (
            (waarde_vast + waarde_variabel + waarde_geclassificeerd)
            * factor_naar_jaar
            * factor_collectief
        )

    def _get_kosten_for_type(
        self,
        *,
        klanttype: str,
        producttype: str,
        kosten_totaal: Decimal,
    ) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        if klanttype == StadsverwarmingKlantType.PARTICULIER and producttype in {
            StadsverwarmingProductType.WARMTE,
            StadsverwarmingProductType.WARMTE_KOUDE,
        }:
            kosten_particulier_warmte = kosten_totaal
        else:
            kosten_particulier_warmte = Decimal("0")

        if klanttype == StadsverwarmingKlantType.PARTICULIER and producttype in {
            StadsverwarmingProductType.KOUDE,
            StadsverwarmingProductType.WARMTE_KOUDE,
        }:
            kosten_particulier_koude = kosten_totaal
        else:
            kosten_particulier_koude = Decimal("0")

        if klanttype == StadsverwarmingKlantType.ZAKELIJK and producttype in {
            StadsverwarmingProductType.WARMTE,
            StadsverwarmingProductType.WARMTE_KOUDE,
        }:
            kosten_zakelijk_warmte = kosten_totaal
        else:
            kosten_zakelijk_warmte = Decimal("0")

        if klanttype == StadsverwarmingKlantType.ZAKELIJK and producttype in {
            StadsverwarmingProductType.KOUDE,
            StadsverwarmingProductType.WARMTE_KOUDE,
        }:
            kosten_zakelijk_warmte_koude = kosten_totaal
        else:
            kosten_zakelijk_warmte_koude = Decimal("0")

        return (
            kosten_particulier_warmte,
            kosten_particulier_koude,
            kosten_zakelijk_warmte,
            kosten_zakelijk_warmte_koude,
        )


class WarmtenetCalculator:
    def calculate(
        self, calculation_input: GebruikersInvoer
    ) -> WarmtenetCalculatorResult:
        buurtcode = calculation_input.buurtcode
        if not buurtcode:
            return WarmtenetCalculatorResult(
                categorie="",
                warmtenet_start=None,
                warmtenet_stop=None,
                warmtenet_mogelijk=False,
            )

        mapping = (
            BuurtcodeWarmteprogramma.objects.select_related("warmteprogramma")
            .filter(buurtcode=buurtcode)
            .first()
        )
        if mapping is None or mapping.warmteprogramma is None:
            return WarmtenetCalculatorResult(
                categorie="",
                warmtenet_start=None,
                warmtenet_stop=None,
                warmtenet_mogelijk=False,
            )

        wp = mapping.warmteprogramma
        jaar_vervangen = calculation_input.jaar_vervangen
        warmtenet_start = wp.warmtenet_start
        warmtenet_mogelijk = bool(
            jaar_vervangen is not None
            and warmtenet_start is not None
            and jaar_vervangen >= warmtenet_start
        )
        return WarmtenetCalculatorResult(
            categorie="" if wp.categorie is None else str(wp.categorie),
            warmtenet_start=wp.warmtenet_start,
            warmtenet_stop=wp.warmtenet_stop,
            warmtenet_mogelijk=warmtenet_mogelijk,
        )


class Eliminatie:
    def calculate(
        self,
        calculation_input: GebruikersInvoer,
        hoofdsysteem_naam: str,
    ) -> dict[str, object]:
        hoofdsysteem_naam = hoofdsysteem_naam
        aantal_woningen = calculation_input.aantal_woningen
        collectief_ruimte_binnen_benodigd = round(
            _get_collectieve_ruimte(
                CollectieveRuimteBinnen,
                hoofdsysteem_naam=hoofdsysteem_naam,
                aantal_woningen=aantal_woningen,
            )
        )
        collectief_ruimte_buiten_benodigd = round(
            _get_collectieve_ruimte(
                CollectieveRuimteBuiten,
                hoofdsysteem_naam=hoofdsysteem_naam,
                aantal_woningen=aantal_woningen,
            )
        )

        eliminatie_kengetal = EliminatieKengetal.objects.get(
            hoofdsysteem__naam=hoofdsysteem_naam
        )

        redenen: list[str] = []

        max_label = (
            "∞"
            if eliminatie_kengetal.woningen_max is None
            else str(eliminatie_kengetal.woningen_max)
        )
        if not (
            aantal_woningen >= eliminatie_kengetal.woningen_min
            and (
                eliminatie_kengetal.woningen_max is None
                or aantal_woningen <= eliminatie_kengetal.woningen_max
            )
        ):
            reden = f"{hoofdsysteem_naam} is het meest geschikt voor gebouwen tussen {eliminatie_kengetal.woningen_min} en {max_label} woningen (er zijn {aantal_woningen} woningen in de VvE)."
            if aantal_woningen < eliminatie_kengetal.woningen_min:
                reden += (
                    " Dit systeem is misschien mogelijk als u samenwerkt met gebouwen naast of dicht bij uw gebouw."
                    " Bespreek dit met die buren en vul de keuzewijzer opnieuw in met de gegevens van alle gebouwen samen."
                )
            redenen.append(reden)

        if (
            calculation_input.beschikbare_ruimte_in_woning_m2 is not None
            and calculation_input.beschikbare_ruimte_in_woning_m2
            < eliminatie_kengetal.benodigde_ruimte_in_woning_m2
        ):
            redenen.append(
                f"Er is te weinig ruimte in de woning voor {hoofdsysteem_naam} (ongeveer nodig: {round(eliminatie_kengetal.benodigde_ruimte_in_woning_m2, 1)} m²)."
                " Kijk of u ruimte kunt vrijmaken. Vul de keuzewijzer daarna opnieuw in met de nieuwe hoeveelheid ruimte."
            )

        if (
            calculation_input.beschikbare_collectieve_ruimte_binnen_m2 is not None
            and calculation_input.beschikbare_collectieve_ruimte_binnen_m2
            < collectief_ruimte_binnen_benodigd
        ):
            redenen.append(
                f"Er is te weinig gezamenlijke binnenruimte voor {hoofdsysteem_naam} (ongeveer nodig: {collectief_ruimte_binnen_benodigd} m²)."
            )

        if (
            _beschikbare_collectieve_ruimte_buiten_m2(calculation_input)
            < collectief_ruimte_buiten_benodigd
        ):
            redenen.append(
                f"Er is te weinig gezamenlijke buitenruimte voor {hoofdsysteem_naam} (ongeveer nodig: {collectief_ruimte_buiten_benodigd} m²)."
                " Kijk of u buitenruimte kunt vrijmaken. Vul de keuzewijzer daarna in met de nieuwe hoeveelheid ruimte."
            )

        if (
            eliminatie_kengetal.mechanische_ventilatie_nodig
            and not calculation_input.mechanische_ventilatie_aanwezig
        ):
            redenen.append(
                f"Voor {hoofdsysteem_naam} is mechanische ventilatie nodig. Uw gebouw heeft dat nu niet."
                " Gaat u het gebouw verbouwen en komt er mechanische ventilatie? Vul de keuzewijzer dan opnieuw in met deze informatie."
            )

        if calculation_input.wens_tot_koelen and not eliminatie_kengetal.kan_koelen:
            redenen.append(
                f"Koeling is gewenst, maar {hoofdsysteem_naam} kan niet koelen."
            )

        if eliminatie_kengetal.stadsverwarming_nodig:
            if (
                calculation_input.buurtcode
                and calculation_input.jaar_vervangen is not None
            ):
                warmtenet_berekening = WarmtenetCalculator().calculate(
                    calculation_input
                )
                if not warmtenet_berekening.warmtenet_mogelijk:
                    if (
                        warmtenet_berekening.warmtenet_start is None
                        or warmtenet_berekening.warmtenet_start
                        > (datetime.datetime.now().year + 20)
                    ):
                        redenen.append(
                            "Er is geen warmtenet in uw buurt, en er zijn ook geen plannen om dat aan te leggen."
                        )
                    elif (
                        warmtenet_berekening.warmtenet_start
                        <= datetime.datetime.now().year + 20
                    ):
                        redenen.append(
                            f"Er wordt tussen {warmtenet_berekening.warmtenet_start} en {warmtenet_berekening.warmtenet_stop} een warmtenet verwacht in uw buurt. Dit is later dan de verduurzaming in {calculation_input.jaar_vervangen}."
                        )

        is_mogelijk = len(redenen) == 0

        return {
            "is_mogelijk": is_mogelijk,
            "redenen": redenen,
        }


class MultiCriteriaAnalyse:
    def calculate(
        self,
        calculation_input: GebruikersInvoer,
        energie_calculation: EnergieCalculatorFullResult,
    ) -> list[MultiCriteriaAnalyseRow]:
        return self.calculate_met_toelichting(
            calculation_input=calculation_input,
            energie_calculation=energie_calculation,
        ).rows

    def calculate_met_toelichting(
        self,
        calculation_input: GebruikersInvoer,
        energie_calculation: EnergieCalculatorFullResult,
    ) -> MultiCriteriaAnalyseToelichting:
        from apps.systemen.models import Hoofdsysteem

        hoofdsystemen = Hoofdsysteem.objects.order_by("id").prefetch_related(
            "subsystemen"
        )
        hoofdsystemen_list = list(hoofdsystemen)
        eliminatie = Eliminatie()
        weights = self._get_weights()
        omgevingsvergunning_drempel_kw = Conversie.objects.get(
            naam="omgevingsvergunning_drempel_kw"
        ).waarde

        systeem_calculation_results = self._run_systeem_calculations(
            hoofdsystemen_list=hoofdsystemen_list,
            calculation_input=calculation_input,
            energie_calculation=energie_calculation,
            eliminatie=eliminatie,
            omgevingsvergunning_drempel_kw=omgevingsvergunning_drempel_kw,
        )
        metric_lists = self._append_systeem_metrics(
            hoofdsystemen_list=hoofdsystemen_list,
            metrics_by_hoofdsysteem_naam=systeem_calculation_results.metrics_by_hoofdsysteem_naam,
        )
        score_breakdown_by_hoofdsysteem_naam = self._calculate_scores(
            hoofdsystemen_list=hoofdsystemen_list,
            metrics_by_hoofdsysteem_naam=systeem_calculation_results.metrics_by_hoofdsysteem_naam,
            weights=weights,
            metric_lists=metric_lists,
        )
        self._add_score_redenen(
            rows=systeem_calculation_results.rows,
            metrics_by_hoofdsysteem_naam=systeem_calculation_results.metrics_by_hoofdsysteem_naam,
        )
        rows = self._combine_and_sort_results(
            rows=systeem_calculation_results.rows,
            score_by_hoofdsysteem_naam={
                naam: breakdown.totaal
                for naam, breakdown in score_breakdown_by_hoofdsysteem_naam.items()
            },
        )
        return MultiCriteriaAnalyseToelichting(
            rows=rows,
            score_breakdown_by_hoofdsysteem_naam=score_breakdown_by_hoofdsysteem_naam,
        )

    def _calculate_subsysteem_tco(
        self,
        *,
        hoofdsysteem: Hoofdsysteem,
        energie_calculation: EnergieCalculatorFullResult,
        calculation_input: GebruikersInvoer,
        scenario: ScenarioKeuze = ScenarioKeuze.MIDDEN,
    ) -> Decimal:
        subsysteem_tco = Decimal("0")
        for subsysteem in hoofdsysteem.subsystemen.all():
            if not subsysteem.calculation_method:
                continue
            subs_full = subsysteem.calculate(
                scenarios=(scenario,),
                energie_calculation=energie_calculation,
                calculation_input=calculation_input,
            )
            subsysteem_tco += subs_full.by_scenario[str(scenario)].berekening.tco
        return subsysteem_tco

    def _calculate_eliminatie(
        self,
        *,
        eliminatie: Eliminatie,
        calculation_input: GebruikersInvoer,
        hoofdsysteem_naam: str,
    ) -> tuple[bool, list[str]]:
        elim = eliminatie.calculate(calculation_input, hoofdsysteem_naam)
        is_mogelijk = bool(elim.get("is_mogelijk"))
        redenen_any = elim.get("redenen")
        if not isinstance(redenen_any, list):
            redenen_any = []
        redenen = cast(list[str], redenen_any)
        return is_mogelijk, redenen

    def _build_metrics(
        self,
        *,
        hoofdsysteem: Hoofdsysteem,
        full,
        calculation_input: GebruikersInvoer,
        tco: Decimal,
    ) -> Metrics:
        eliminatie_kengetal = EliminatieKengetal.objects.get(hoofdsysteem=hoofdsysteem)
        ruimte_in_woning = self._to_decimal(
            eliminatie_kengetal.benodigde_ruimte_in_woning_m2
        )
        collectieve_ruimte_binnen_benodigd = self._to_decimal(
            _get_collectieve_ruimte(
                CollectieveRuimteBinnen,
                hoofdsysteem_naam=hoofdsysteem.naam,
                aantal_woningen=calculation_input.aantal_woningen,
            )
        )
        collectieve_ruimte_buiten_benodigd = self._to_decimal(
            _get_collectieve_ruimte(
                CollectieveRuimteBuiten,
                hoofdsysteem_naam=hoofdsysteem.naam,
                aantal_woningen=calculation_input.aantal_woningen,
            )
        )
        if self._is_bodemsysteem(hoofdsysteem):
            collectieve_ruimte_tuin_benodigd = self._to_decimal(
                _get_collectieve_ruimte(
                    CollectieveRuimteTuin,
                    hoofdsysteem_naam=hoofdsysteem.naam,
                    aantal_woningen=calculation_input.aantal_woningen,
                )
            )
        else:
            collectieve_ruimte_tuin_benodigd = Decimal("0")

        mca_kengetal = MultiCriteriaAnalyseKengetal.objects.get(
            hoofdsysteem__naam=hoofdsysteem.naam
        )
        huidig_systeem = (
            mca_kengetal.huidig_systeem_collectief
            if calculation_input.huidig_systeem == HuidigSysteemChoices.COLLECTIEF
            else mca_kengetal.huidig_systeem_individueel
        )
        vloerverwarming = (
            mca_kengetal.vloerverwarming_aanwezig_waar
            if calculation_input.vloerverwarming_aanwezig
            else mca_kengetal.vloerverwarming_aanwezig_onwaar
        )

        elektrisch_vermogen = self._to_decimal(
            full.by_scenario[ScenarioKeuze.MIDDEN].elektrisch_vermogen
        )

        return Metrics(
            tco=self._to_decimal(tco),
            elektrisch_vermogen=elektrisch_vermogen,
            ruimte_in_woning=ruimte_in_woning,
            collectieve_ruimte_binnen_benodigd=collectieve_ruimte_binnen_benodigd,
            collectieve_ruimte_buiten_benodigd=collectieve_ruimte_buiten_benodigd,
            collectieve_ruimte_tuin_benodigd=collectieve_ruimte_tuin_benodigd,
            huidig_systeem=self._to_decimal(huidig_systeem),
            vloerverwarming=self._to_decimal(vloerverwarming),
            verbruikt_elektriciteit=mca_kengetal.verbruikt_elektriciteit,
        )

    def _run_systeem_calculations(
        self,
        *,
        hoofdsystemen_list: list[Hoofdsysteem],
        calculation_input: GebruikersInvoer,
        energie_calculation: EnergieCalculatorFullResult,
        eliminatie: Eliminatie,
        omgevingsvergunning_drempel_kw: Decimal,
    ) -> PreparedRowsAndMetrics:
        rows: list[MultiCriteriaAnalyseRow] = []
        metrics_by_hoofdsysteem_naam: dict[str, Metrics] = {}
        warmteprogramma_context = self._get_warmteprogramma_match_context(
            calculation_input
        )
        isolatie_popup = self._should_show_isolatie_popup(
            calculation_input=calculation_input,
            energie_calculation=energie_calculation,
        )

        for hoofdsysteem in hoofdsystemen_list:
            full = hoofdsysteem.calculate(energie_calculation=energie_calculation)
            subsysteem_tco_midden = self._calculate_subsysteem_tco(
                hoofdsysteem=hoofdsysteem,
                energie_calculation=energie_calculation,
                calculation_input=calculation_input,
            )
            tco_midden = (
                full.by_scenario[ScenarioKeuze.MIDDEN].tco + subsysteem_tco_midden
            ).quantize(Decimal("0.01"))

            subsysteem_tco_laag = self._calculate_subsysteem_tco(
                hoofdsysteem=hoofdsysteem,
                energie_calculation=energie_calculation,
                calculation_input=calculation_input,
                scenario=ScenarioKeuze.LAAG,
            )
            tco_laag = (
                full.by_scenario[ScenarioKeuze.LAAG].tco + subsysteem_tco_laag
            ).quantize(Decimal("0.01"))

            subsysteem_tco_hoog = self._calculate_subsysteem_tco(
                hoofdsysteem=hoofdsysteem,
                energie_calculation=energie_calculation,
                calculation_input=calculation_input,
                scenario=ScenarioKeuze.HOOG,
            )
            tco_hoog = (
                full.by_scenario[ScenarioKeuze.HOOG].tco + subsysteem_tco_hoog
            ).quantize(Decimal("0.01"))

            metrics = self._build_metrics(
                hoofdsysteem=hoofdsysteem,
                full=full,
                calculation_input=calculation_input,
                tco=tco_midden,
            )

            is_mogelijk, redenen = self._calculate_eliminatie(
                eliminatie=eliminatie,
                calculation_input=calculation_input,
                hoofdsysteem_naam=hoofdsysteem.naam,
            )

            rows.append(
                {
                    "naam": hoofdsysteem.naam,
                    "beschrijving": str(hoofdsysteem.beschrijving or ""),
                    "beschrijving_url": str(hoofdsysteem.beschrijving_url or ""),
                    "beschrijving_url_title": str(
                        hoofdsysteem.beschrijving_url_title or ""
                    ),
                    "warmteprogramma_tekst": self._build_warmteprogramma_tekst(
                        warmteprogramma_context=warmteprogramma_context,
                        hoofdsysteem=hoofdsysteem,
                    ),
                    "isolatie_popup": isolatie_popup,
                    "past_in_tuin": self._past_in_tuin(
                        hoofdsysteem=hoofdsysteem,
                        calculation_input=calculation_input,
                    ),
                    "omgevingsvergunning": self._build_omgevingsvergunning_text(
                        hoofdsysteem=hoofdsysteem,
                        energie_calculation=energie_calculation,
                        calculation_input=calculation_input,
                        omgevingsvergunning_drempel_kw=omgevingsvergunning_drempel_kw,
                    ),
                    "tco": float(tco_midden),
                    "score": round(Decimal("0")),
                    "kosten_per_woning_per_jaar": round(tco_midden / Decimal("30")),
                    "kosten_per_woning_per_jaar_laag": tco_laag / Decimal("30"),
                    "kosten_per_woning_per_jaar_hoog": tco_hoog / Decimal("30"),
                    "ruimtevraag": _build_ruimtevraag(metrics=metrics),
                    "is_mogelijk": is_mogelijk,
                    "redenen_niet_mogelijk": redenen,
                }
            )

            metrics_by_hoofdsysteem_naam[hoofdsysteem.naam] = metrics

        return PreparedRowsAndMetrics(
            rows=rows,
            metrics_by_hoofdsysteem_naam=metrics_by_hoofdsysteem_naam,
        )

    def _get_warmteprogramma_match_context(
        self, calculation_input: GebruikersInvoer
    ) -> WarmteprogrammaMatchContext | None:
        buurtcode = calculation_input.buurtcode
        if not buurtcode:
            return None

        mapping = (
            BuurtcodeWarmteprogramma.objects.select_related("warmteprogramma")
            .prefetch_related("warmteprogramma__hoofdsystemen")
            .filter(buurtcode=buurtcode)
            .first()
        )
        if mapping is None or mapping.warmteprogramma is None:
            return None

        warmteprogramma: Warmteprogramma = mapping.warmteprogramma
        if not warmteprogramma.categorie:
            return None

        return WarmteprogrammaMatchContext(
            categorie=str(warmteprogramma.categorie),
            passende_hoofdsysteem_namen=frozenset(
                warmteprogramma.hoofdsystemen.values_list("naam", flat=True)
            ),
        )

    def _build_warmteprogramma_tekst(
        self,
        *,
        warmteprogramma_context: WarmteprogrammaMatchContext | None,
        hoofdsysteem: Hoofdsysteem,
    ) -> str:
        if warmteprogramma_context is None:
            return ""

        hoofdsysteem_naam = hoofdsysteem.naam.lower()
        if hoofdsysteem.naam in warmteprogramma_context.passende_hoofdsysteem_namen:
            return (
                "Volgens de Transitievisie Warmte valt uw buurt binnen de categorie "
                f"{warmteprogramma_context.categorie}. Een {hoofdsysteem_naam} sluit hierbij aan. "
                "Wat dit precies betekent, is op dit moment nog niet duidelijk. "
                "Mogelijk wordt er nu of in de toekomst ondersteuning of subsidie "
                "geboden voor technieken die binnen deze categorie vallen."
            )

        return (
            "Volgens de Transitievisie Warmte valt uw buurt binnen de categorie "
            f"{warmteprogramma_context.categorie}. Een {hoofdsysteem_naam} past niet binnen deze categorie. "
            "Het is op dit moment nog niet duidelijk welke gevolgen dit heeft. "
            "Het is mogelijk dat huidige of toekomstige ondersteuning zich richt op "
            "technieken die wel binnen deze categorie vallen."
        )

    def _build_omgevingsvergunning_text(
        self,
        *,
        hoofdsysteem: Hoofdsysteem,
        energie_calculation: EnergieCalculatorFullResult,
        calculation_input: GebruikersInvoer,
        omgevingsvergunning_drempel_kw: Decimal,
    ) -> str:
        bodemzijdig_vermogen_kw = self._get_bodemzijdig_vermogen_kw(
            hoofdsysteem=hoofdsysteem,
            energie_calculation=energie_calculation,
            calculation_input=calculation_input,
        )
        if bodemzijdig_vermogen_kw is None:
            return ""

        drempel_kw = omgevingsvergunning_drempel_kw
        if bodemzijdig_vermogen_kw > drempel_kw:
            return (
                f"Dit systeem haalt meer dan {round(drempel_kw)}kW warmte uit de bodem. "
                "Er is een omgevingsvergunning nodig."
            )

        return (
            f"Dit systeem haalt minder dan {round(drempel_kw)}kW warmte uit de bodem. "
            "Er is een kans dat u geen omgevingsvergunning nodig heeft."
        )

    def _should_show_isolatie_popup(
        self,
        *,
        calculation_input: GebruikersInvoer,
        energie_calculation: EnergieCalculatorFullResult,
    ) -> bool:
        drempelwaarde = self._get_isolatie_popup_drempelwaarde()
        if drempelwaarde is None:
            return False

        bruto_vloeroppervlak = self._to_decimal(calculation_input.bruto_vloeroppervlak)
        if bruto_vloeroppervlak <= 0:
            return False

        cv_result = energie_calculation.by_scenario[str(ScenarioKeuze.MIDDEN)][
            EnergieType.CV
        ]
        conversie_m3gas_naar_kwh = self._to_decimal(
            Conversie.objects.get(naam="m3gas_naar_kwh").waarde
        )
        warmtevraag_kwh_gebouw = cv_result.gas_m3_per_year * conversie_m3gas_naar_kwh
        warmtevraag_kwh_per_m2 = warmtevraag_kwh_gebouw / bruto_vloeroppervlak
        return warmtevraag_kwh_per_m2 > drempelwaarde

    def _get_isolatie_popup_drempelwaarde(self) -> Decimal | None:
        row = AlgemeenKengetal.objects.filter(
            scenario=ScenarioKeuze.MIDDEN,
            naam="DREMPELWAARDE_ISOLATIESTOP",
        ).first()
        if row is None:
            return None
        return self._to_decimal(row.waarde)

    def _past_in_tuin(
        self,
        *,
        hoofdsysteem: Hoofdsysteem,
        calculation_input: GebruikersInvoer,
    ) -> bool | None:
        if not self._is_bodemsysteem(hoofdsysteem):
            return None

        benodigde_tuinruimte = self._to_decimal(
            _get_collectieve_ruimte(
                CollectieveRuimteTuin,
                hoofdsysteem_naam=hoofdsysteem.naam,
                aantal_woningen=calculation_input.aantal_woningen,
            )
        )
        beschikbare_tuinruimte = self._to_decimal(
            calculation_input.beschikbare_collectieve_ruimte_tuin_m2
        )
        return benodigde_tuinruimte <= beschikbare_tuinruimte

    def _get_bodemzijdig_vermogen_kw(
        self,
        *,
        hoofdsysteem: Hoofdsysteem,
        energie_calculation: EnergieCalculatorFullResult,
        calculation_input: GebruikersInvoer,
    ) -> Decimal | None:
        for subsysteem in hoofdsysteem.subsystemen.all():
            if subsysteem.calculation_method not in {"openbron", "gbs"}:
                continue

            subsysteem_result = subsysteem.calculate(
                scenarios=(ScenarioKeuze.MIDDEN,),
                energie_calculation=energie_calculation,
                calculation_input=calculation_input,
            )
            berekening = subsysteem_result.by_scenario[ScenarioKeuze.MIDDEN].berekening
            if berekening.bodemzijdig_vermogen_kw is not None:
                return berekening.bodemzijdig_vermogen_kw

        return None

    def _is_bodemsysteem(self, hoofdsysteem: Hoofdsysteem) -> bool:
        return (
            any(
                subsysteem.calculation_method in {"openbron", "gbs"}
                for subsysteem in hoofdsysteem.subsystemen.all()
            )
            or "Individuele bodemlus" in hoofdsysteem.naam
        )

    def _append_systeem_metrics(
        self,
        *,
        hoofdsystemen_list: list[Hoofdsysteem],
        metrics_by_hoofdsysteem_naam: dict[str, Metrics],
    ) -> MetricLists:
        tco_values: list[Decimal] = []
        elektrisch_vermogen_values: list[Decimal] = []
        ruimte_in_woning_values: list[Decimal] = []
        collectief_ruimte_binnen_values: list[Decimal] = []
        collectief_ruimte_buiten_values: list[Decimal] = []
        huidig_systeem_values: list[Decimal] = []
        vloerverwarming_values: list[Decimal] = []

        for hoofdsysteem in hoofdsystemen_list:
            metrics = metrics_by_hoofdsysteem_naam[hoofdsysteem.naam]
            tco_values.append(metrics.tco)
            elektrisch_vermogen_values.append(metrics.elektrisch_vermogen)
            ruimte_in_woning_values.append(metrics.ruimte_in_woning)
            collectief_ruimte_binnen_values.append(
                metrics.collectieve_ruimte_binnen_benodigd
            )
            collectief_ruimte_buiten_values.append(
                metrics.collectieve_ruimte_buiten_benodigd
            )
            huidig_systeem_values.append(metrics.huidig_systeem)
            vloerverwarming_values.append(metrics.vloerverwarming)

        return MetricLists(
            tco=tco_values,
            elektrisch_vermogen=elektrisch_vermogen_values,
            ruimte_in_woning=ruimte_in_woning_values,
            collectieve_ruimte_binnen_benodigd=collectief_ruimte_binnen_values,
            collectieve_ruimte_buiten_benodigd=collectief_ruimte_buiten_values,
            huidig_systeem=huidig_systeem_values,
            vloerverwarming=vloerverwarming_values,
        )

    def _ranked_messages(
        self,
        *,
        namen: list[str],
        value_by_naam: dict[str, Decimal],
        best: str,
        average: str,
        worst: str,
    ) -> dict[str, str]:
        ordered = sorted(
            namen,
            key=lambda naam: (value_by_naam.get(naam, Decimal("0")), naam),
        )
        result: dict[str, str] = {}
        # Lower value is better: top 3 → best, next 4 → average, rest → worst.
        for idx, naam in enumerate(ordered):
            if idx < 3:
                result[naam] = best
            elif idx < 7:
                result[naam] = average
            else:
                result[naam] = worst
        return result

    def _add_score_redenen(
        self,
        *,
        rows: list[MultiCriteriaAnalyseRow],
        metrics_by_hoofdsysteem_naam: dict[str, Metrics],
    ) -> None:
        namen = [r["naam"] for r in rows]

        tco_by_naam = {naam: metrics_by_hoofdsysteem_naam[naam].tco for naam in namen}
        elektrisch_by_naam = {
            naam: metrics_by_hoofdsysteem_naam[naam].elektrisch_vermogen
            for naam in namen
        }
        ruimte_by_naam = {
            naam: (
                metrics_by_hoofdsysteem_naam[naam].ruimte_in_woning
                + metrics_by_hoofdsysteem_naam[naam].collectieve_ruimte_binnen_benodigd
                + metrics_by_hoofdsysteem_naam[naam].collectieve_ruimte_buiten_benodigd
            )
            for naam in namen
        }
        tco_msg = self._ranked_messages(
            namen=namen,
            value_by_naam=tco_by_naam,
            best=RedenenScoreMessages.TCO_BEST,
            average=RedenenScoreMessages.TCO_AVERAGE,
            worst=RedenenScoreMessages.TCO_WORST,
        )
        elektrisch_msg = self._ranked_messages(
            namen=namen,
            value_by_naam=elektrisch_by_naam,
            best=RedenenScoreMessages.ELEKTRISCH_BEST,
            average=RedenenScoreMessages.ELEKTRISCH_AVERAGE,
            worst=RedenenScoreMessages.ELEKTRISCH_WORST,
        )
        ruimte_msg = self._ranked_messages(
            namen=namen,
            value_by_naam=ruimte_by_naam,
            best=RedenenScoreMessages.RUIMTE_BEST,
            average=RedenenScoreMessages.RUIMTE_AVERAGE,
            worst=RedenenScoreMessages.RUIMTE_WORST,
        )
        for row in rows:
            naam = row["naam"]
            row["redenen_score"] = [
                tco_msg.get(naam, ""),
                (
                    elektrisch_msg.get(naam, "")
                    if metrics_by_hoofdsysteem_naam[naam].verbruikt_elektriciteit
                    else RedenenScoreMessages.ELEKTRISCH_GEEN
                ),
                ruimte_msg.get(naam, ""),
                self._aanpassing_message(metrics=metrics_by_hoofdsysteem_naam[naam]),
            ]

    @staticmethod
    def _aanpassing_message(*, metrics: Metrics) -> str:
        # Kengetallen are 0/1, where 1 means it matches the current situation.
        if not metrics.huidig_systeem:
            return RedenenScoreMessages.AANPASSING_WORST
        if metrics.vloerverwarming:
            return RedenenScoreMessages.AANPASSING_BEST
        return RedenenScoreMessages.AANPASSING_AVERAGE

    def _calculate_scores(
        self,
        *,
        hoofdsystemen_list: list[Hoofdsysteem],
        metrics_by_hoofdsysteem_naam: dict[str, Metrics],
        weights: Weights,
        metric_lists: MetricLists,
    ) -> dict[str, ScoreBreakdown]:
        breakdown_by_hoofdsysteem_naam: dict[str, ScoreBreakdown] = {}

        for hoofdsysteem in hoofdsystemen_list:
            metrics = metrics_by_hoofdsysteem_naam[hoofdsysteem.naam]

            breakdown_by_hoofdsysteem_naam[hoofdsysteem.naam] = ScoreBreakdown(
                componenten=(
                    self._normalized_component(
                        hoofdcriterium="TCO",
                        subcriterium="TCO",
                        values=metric_lists.tco,
                        waarde=metrics.tco,
                        weging_hoofdcriterium=weights.weging_tco,
                        weging_subcriterium=Decimal("1"),
                    ),
                    self._normalized_component(
                        hoofdcriterium="Vermogen",
                        subcriterium="Vermogen",
                        values=metric_lists.elektrisch_vermogen,
                        waarde=metrics.elektrisch_vermogen,
                        weging_hoofdcriterium=weights.weging_vermogen,
                        weging_subcriterium=Decimal("1"),
                    ),
                    self._normalized_component(
                        hoofdcriterium="Ruimtebeslag",
                        subcriterium="Woning",
                        values=metric_lists.ruimte_in_woning,
                        waarde=metrics.ruimte_in_woning,
                        weging_hoofdcriterium=weights.weging_ruimtebeslag,
                        weging_subcriterium=weights.weging_ruimtebeslag_woning,
                    ),
                    self._normalized_component(
                        hoofdcriterium="Ruimtebeslag",
                        subcriterium="COL binnen",
                        values=metric_lists.collectieve_ruimte_binnen_benodigd,
                        waarde=metrics.collectieve_ruimte_binnen_benodigd,
                        weging_hoofdcriterium=weights.weging_ruimtebeslag,
                        weging_subcriterium=weights.weging_ruimtebeslag_collectief_binnen,
                    ),
                    self._normalized_component(
                        hoofdcriterium="Ruimtebeslag",
                        subcriterium="COL buiten",
                        values=metric_lists.collectieve_ruimte_buiten_benodigd,
                        waarde=metrics.collectieve_ruimte_buiten_benodigd,
                        weging_hoofdcriterium=weights.weging_ruimtebeslag,
                        weging_subcriterium=weights.weging_ruimtebeslag_collectief_buiten,
                    ),
                    self._direct_component(
                        hoofdcriterium="Impact aanpassingen",
                        subcriterium="Aanpassingen - systeem",
                        waarde=metrics.huidig_systeem,
                        weging_hoofdcriterium=weights.weging_aanpassing,
                        weging_subcriterium=weights.weging_aanpassing_systeem,
                    ),
                    self._direct_component(
                        hoofdcriterium="Impact aanpassingen",
                        subcriterium="Aanpassingen - Vloerverwarming",
                        waarde=metrics.vloerverwarming,
                        weging_hoofdcriterium=weights.weging_aanpassing,
                        weging_subcriterium=weights.weging_aanpassing_vloerverwarming,
                    ),
                )
            )

        return breakdown_by_hoofdsysteem_naam

    def _normalized_component(
        self,
        *,
        hoofdcriterium: str,
        subcriterium: str,
        values: list[Decimal],
        waarde: Decimal,
        weging_hoofdcriterium: Decimal,
        weging_subcriterium: Decimal,
    ) -> ScoreComponent:
        genormaliseerd = self._inverse_min_max_normalize(values, waarde)
        return ScoreComponent(
            hoofdcriterium=hoofdcriterium,
            subcriterium=subcriterium,
            weging_hoofdcriterium=weging_hoofdcriterium,
            weging_subcriterium=weging_subcriterium,
            bijdrage=genormaliseerd * weging_subcriterium * weging_hoofdcriterium,
        )

    @staticmethod
    def _direct_component(
        *,
        hoofdcriterium: str,
        subcriterium: str,
        waarde: Decimal,
        weging_hoofdcriterium: Decimal,
        weging_subcriterium: Decimal,
    ) -> ScoreComponent:
        # Kengetallen are 0/1 where 1 is better, so they are used as-is.
        return ScoreComponent(
            hoofdcriterium=hoofdcriterium,
            subcriterium=subcriterium,
            weging_hoofdcriterium=weging_hoofdcriterium,
            weging_subcriterium=weging_subcriterium,
            bijdrage=waarde * weging_subcriterium * weging_hoofdcriterium,
        )

    def _combine_and_sort_results(
        self,
        *,
        rows: list[MultiCriteriaAnalyseRow],
        score_by_hoofdsysteem_naam: dict[str, Decimal],
    ) -> list[MultiCriteriaAnalyseRow]:
        for row in rows:
            hoofdsysteem_naam = row["naam"]
            score = score_by_hoofdsysteem_naam.get(hoofdsysteem_naam, Decimal("0"))
            row["score"] = round(score)

        def _sort_key(row: MultiCriteriaAnalyseRow) -> tuple[bool, Decimal, str]:
            naam = row["naam"]
            score = score_by_hoofdsysteem_naam.get(naam, Decimal("0"))
            return (
                not bool(row["is_mogelijk"]),
                -score,
                naam,
            )

        rows.sort(key=_sort_key)
        return rows

    def _get_weights(self) -> Weights:
        return Weights(
            weging_tco=self._to_decimal(
                McdaHoofdcriterium.objects.get(naam="TCO").wegingsfactor
            ),
            weging_vermogen=self._to_decimal(
                McdaHoofdcriterium.objects.get(naam="Vermogen").wegingsfactor
            ),
            weging_ruimtebeslag=self._to_decimal(
                McdaHoofdcriterium.objects.get(naam="Ruimtebeslag").wegingsfactor
            ),
            weging_aanpassing=self._to_decimal(
                McdaHoofdcriterium.objects.get(naam="Impact aanpassingen").wegingsfactor
            ),
            weging_ruimtebeslag_woning=self._to_decimal(
                McdaSubcriterium.objects.get(naam="Woning").relatieve_wegingsfactor
            ),
            weging_ruimtebeslag_collectief_binnen=self._to_decimal(
                McdaSubcriterium.objects.get(naam="COL binnen").relatieve_wegingsfactor
            ),
            weging_ruimtebeslag_collectief_buiten=self._to_decimal(
                McdaSubcriterium.objects.get(naam="COL buiten").relatieve_wegingsfactor
            ),
            weging_aanpassing_systeem=self._to_decimal(
                McdaSubcriterium.objects.get(
                    naam="Aanpassingen - systeem"
                ).relatieve_wegingsfactor
            ),
            weging_aanpassing_vloerverwarming=self._to_decimal(
                McdaSubcriterium.objects.get(
                    naam="Aanpassingen - Vloerverwarming"
                ).relatieve_wegingsfactor
            ),
        )

    @staticmethod
    def _to_decimal(value: object) -> Decimal:
        return Decimal(str(value))

    # (Highest value - input) / (Highest value - Lowest value)
    @staticmethod
    def _inverse_min_max_normalize(values: list[Decimal], input: Decimal) -> Decimal:
        if not values:
            return Decimal("0")

        max_val = max(values)
        min_val = min(values)
        if max_val == min_val:
            return Decimal("0")
        return (max_val - input) / (max_val - min_val)


def _get_collectieve_ruimte(
    model,
    *,
    hoofdsysteem_naam: str,
    aantal_woningen: int,
) -> Decimal:
    value = (
        model.objects.filter(
            hoofdsysteem__naam=hoofdsysteem_naam,
            n_min__lte=aantal_woningen,
        )
        .filter(Q(n_max__isnull=True) | Q(n_max__gte=aantal_woningen))
        .order_by("-n_min")
        .values_list("vereiste_m2", flat=True)
        .first()
    )
    if value is None:
        raise model.DoesNotExist(
            f"Missing {model.__name__} for hoofdsysteem={hoofdsysteem_naam!r}, aantal_woningen={aantal_woningen}"
        )
    return value


def _beschikbare_collectieve_ruimte_buiten_m2(
    calculation_input: GebruikersInvoer,
) -> Decimal:
    return Decimal(
        str(calculation_input.beschikbare_collectieve_ruimte_tuin_m2)
    ) + Decimal(str(calculation_input.beschikbare_collectieve_ruimte_dak_m2))
