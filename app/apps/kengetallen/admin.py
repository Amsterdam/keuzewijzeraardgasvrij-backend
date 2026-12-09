from decimal import Decimal
from typing import Any

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.utils import timezone

from apps.auditlog.admin import AuditedAdmin
from .models import (
    AlgemeenKengetal,
    BuurtcodeWarmteprogramma,
    CollectieveRuimteBinnen,
    CollectieveRuimteBuiten,
    CollectieveRuimteTuin,
    CollectieveWarmtepompKengetal,
    EliminatieKengetal,
    GasverbruikGegeven,
    GelijktijdigheidCV,
    Hoofdkengetal,
    KengetallenTransfer,
    McdaHoofdcriterium,
    McdaSubcriterium,
    MultiCriteriaAnalyseKengetal,
    StadsverwarmingKengetal,
    Subkengetal,
    Warmteprogramma,
)
from .transfer import (
    TRANSFER_MODELS,
    TransferError,
    apply_import,
    build_diff,
    export_json,
    parse,
)

TRANSFER_SESSION_KEY = "kengetallen_transfer_payload"

ADMIN_FIELD_LABELS = {
    Subkengetal: {
        "investeringskosten": "Investeringskosten (€)",
        "levensduur": "Levensduur (jaar)",
        "beheer_en_onderhoud": "Beheer en onderhoud [%/inv]",
        "staffel": "Aantal woningen staffel",
        "verhouding_vermogen_bron": "Verhouding vermogen bron/WP",
        "debiet_bron": "Debiet bron [m3/h]",
        "energie_bron": "Energie bron [kJ/kg.K]",
        "delta_temperatuur_retour": "ΔT retour [K]",
        "onttrekkingsvermogen": "Ontrekkingsvermogen [kW/lus]",
    },
    CollectieveRuimteBinnen: {
        "n_min": "Minimum aantal woningen",
        "n_max": "Maximum aantal woningen",
        "vereiste_m2": "Vereiste ruimte binnen (m2)",
    },
    CollectieveRuimteBuiten: {
        "n_min": "Minimum aantal woningen",
        "n_max": "Maximum aantal woningen",
        "vereiste_m2": "Vereiste ruimte buiten (m2)",
    },
    CollectieveRuimteTuin: {
        "n_min": "Minimum aantal woningen",
        "n_max": "Maximum aantal woningen",
        "vereiste_m2": "Vereiste ruimte tuin (m2)",
    },
    EliminatieKengetal: {
        "woningen_min": "Minimum aantal woningen",
        "woningen_max": "Maximum aantal woningen",
        "benodigde_ruimte_in_woning_m2": "Benodigde ruimte in woning (m2)",
        "stadsverwarming_nodig": "Stadsverwarming nodig",
        "mechanische_ventilatie_nodig": "Mechanische ventilatie nodig",
        "kan_koelen": "Kan koelen",
        "laag_energieverbruik": "Laag energieverbruik",
    },
    McdaHoofdcriterium: {
        "wegingsfactor": "Wegingsfactor",
    },
    McdaSubcriterium: {
        "relatieve_wegingsfactor": "Relatieve wegingsfactor",
    },
    GelijktijdigheidCV: {
        "n_min": "Minimum aantal woningen",
        "n_max": "Maximum aantal woningen",
        "factor": "Gelijktijdigheidsfactor cv",
    },
    Warmteprogramma: {
        "categorie": "Categorie warmteprogramma",
        "warmtenet_start": "Startjaar warmtenet",
        "warmtenet_stop": "Eindjaar warmtenet",
    },
    BuurtcodeWarmteprogramma: {
        "buurtcode": "Buurtcode",
        "warmteprogramma": "Warmteprogramma categorie",
    },
    StadsverwarmingKengetal: {
        "klanttype": "Klanttype",
        "producttype": "Producttype",
        "kostetype": "Kostentype",
        "eenheid": "Eenheid",
        "interval": "Interval",
        "vermogen_berekenen_op": "Vermogen berekenen op",
        "kw_min": "Minimum vermogen (kW)",
        "kw_max": "Maximum vermogen (kW)",
        "positieve_factor": "Positieve factor",
        "negatieve_factor": "Negatieve factor",
    },
    GasverbruikGegeven: {
        "gemiddeld_verbruik": "Gemiddeld m3 per woning per jaar",
    },
}


def get_all_field_names(model):
    return [build_admin_field(model, field.name) for field in model._meta.fields]


def get_field_label(model, field_name: str) -> str:
    return ADMIN_FIELD_LABELS.get(model, {}).get(
        field_name, model._meta.get_field(field_name).verbose_name
    )


def build_admin_field(model, field_name: str):
    @admin.display(description=get_field_label(model, field_name), ordering=field_name)
    def display_field(obj: Any):
        return getattr(obj, field_name)

    display_field.__name__ = f"{model.__name__.lower()}_{field_name}"
    return display_field


def format(value: Decimal | None) -> str:
    if value is None:
        return ""
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return str(value.quantize(Decimal("0.01")))


@admin.register(Hoofdkengetal)
class HoofdkengetalAdmin(AuditedAdmin):
    list_display = get_all_field_names(Hoofdkengetal)
    list_select_related = True


@admin.register(Subkengetal)
class SubkengetalAdmin(AuditedAdmin):
    list_display = get_all_field_names(Subkengetal)
    list_select_related = True


@admin.register(AlgemeenKengetal)
class AlgemeenKengetalAdmin(AuditedAdmin):
    list_display = get_all_field_names(AlgemeenKengetal)


@admin.register(GelijktijdigheidCV)
class GelijktijdigheidCVAdmin(AuditedAdmin):
    list_display = get_all_field_names(GelijktijdigheidCV)


@admin.register(GasverbruikGegeven)
class GasverbruikGegevenAdmin(AuditedAdmin):
    list_display = get_all_field_names(GasverbruikGegeven)


@admin.register(CollectieveWarmtepompKengetal)
class CollectieveWarmtepompKengetalAdmin(AuditedAdmin):
    list_display = get_all_field_names(CollectieveWarmtepompKengetal)


@admin.register(CollectieveRuimteBinnen)
class CollectieveRuimteBinnenAdmin(AuditedAdmin):
    list_display = get_all_field_names(CollectieveRuimteBinnen)
    list_select_related = True


@admin.register(CollectieveRuimteBuiten)
class CollectieveRuimteBuitenAdmin(AuditedAdmin):
    list_display = get_all_field_names(CollectieveRuimteBuiten)
    list_select_related = True


@admin.register(CollectieveRuimteTuin)
class CollectieveRuimteTuinAdmin(AuditedAdmin):
    list_display = get_all_field_names(CollectieveRuimteTuin)
    list_select_related = True


@admin.register(EliminatieKengetal)
class EliminatieKengetalAdmin(AuditedAdmin):
    list_display = get_all_field_names(EliminatieKengetal)
    list_select_related = True


@admin.register(MultiCriteriaAnalyseKengetal)
class MultiCriteriaAnalyseKengetalAdmin(AuditedAdmin):
    list_display = (
        "id",
        "hoofdsysteem",
        "huidig_systeem_collectief_2dp",
        "huidig_systeem_individueel_2dp",
        "vloerverwarming_aanwezig_waar_2dp",
        "vloerverwarming_aanwezig_onwaar_2dp",
        "verbruikt_elektriciteit",
    )
    list_select_related = True

    @admin.display(description="Huidig systeem - collectief")
    def huidig_systeem_collectief_2dp(self, obj: MultiCriteriaAnalyseKengetal) -> str:
        return format(obj.huidig_systeem_collectief)

    @admin.display(description="Huidig systeem - individueel")
    def huidig_systeem_individueel_2dp(self, obj: MultiCriteriaAnalyseKengetal) -> str:
        return format(obj.huidig_systeem_individueel)

    @admin.display(description="Vloerverwarming aanwezig WAAR")
    def vloerverwarming_aanwezig_waar_2dp(
        self, obj: MultiCriteriaAnalyseKengetal
    ) -> str:
        return format(obj.vloerverwarming_aanwezig_waar)

    @admin.display(description="Vloerverwarming aanwezig ONWAAR")
    def vloerverwarming_aanwezig_onwaar_2dp(
        self, obj: MultiCriteriaAnalyseKengetal
    ) -> str:
        return format(obj.vloerverwarming_aanwezig_onwaar)


@admin.register(McdaHoofdcriterium)
class McdaHoofdcriteriumAdmin(AuditedAdmin):
    list_display = ("id", "naam", "wegingsfactor_2dp")

    @admin.display(description="Wegingsfactor")
    def wegingsfactor_2dp(self, obj: McdaHoofdcriterium) -> str:
        return format(obj.wegingsfactor)


@admin.register(McdaSubcriterium)
class McdaSubcriteriumAdmin(AuditedAdmin):
    list_display = ("id", "hoofdcriterium", "naam", "relatieve_wegingsfactor_2dp")
    list_select_related = True

    @admin.display(description="Relatieve wegingsfactor")
    def relatieve_wegingsfactor_2dp(self, obj: McdaSubcriterium) -> str:
        return format(obj.relatieve_wegingsfactor)


@admin.register(Warmteprogramma)
class WarmteprogrammaAdmin(AuditedAdmin):
    list_display = get_all_field_names(Warmteprogramma)
    filter_horizontal = ("hoofdsystemen",)


@admin.register(BuurtcodeWarmteprogramma)
class BuurtcodeWarmteprogrammaAdmin(AuditedAdmin):
    list_display = get_all_field_names(BuurtcodeWarmteprogramma)
    list_select_related = True


@admin.register(StadsverwarmingKengetal)
class StadsverwarmingKengetalAdmin(AuditedAdmin):
    list_display = get_all_field_names(StadsverwarmingKengetal)


@admin.register(KengetallenTransfer)
class KengetallenTransferAdmin(admin.ModelAdmin):
    """Exporteren en importeren van kengetallen tussen omgevingen."""

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied

        if request.method == "GET" and "export" in request.GET:
            return self._export_response()

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Kengetallen export / import",
            "environment": settings.ENVIRONMENT or "onbekend",
            "transfer_models": [m._meta.verbose_name_plural for m in TRANSFER_MODELS],
        }

        if request.method == "POST":
            action = request.POST.get("action")
            try:
                if action == "compare":
                    upload = request.FILES.get("file")
                    if upload is None:
                        raise TransferError("Kies een bestand om te importeren.")
                    payload = upload.read().decode("utf-8")
                    diff = build_diff(parse(payload))
                    # Payload server-side bewaren: als hidden form field zou de
                    # grote JSON bij "apply" door de WAF geblokkeerd worden.
                    request.session[TRANSFER_SESSION_KEY] = payload
                    context.update(
                        diff=diff,
                        filename=upload.name,
                    )
                elif action == "apply":
                    payload = request.session.get(TRANSFER_SESSION_KEY)
                    if not payload:
                        raise TransferError(
                            "Geen vergelijking gevonden. Upload het bestand opnieuw."
                        )
                    diff = apply_import(
                        payload,
                        user=request.user,
                        expected_fingerprint=request.POST.get("fingerprint"),
                    )
                    request.session.pop(TRANSFER_SESSION_KEY, None)
                    totals = diff.totals
                    self.message_user(
                        request,
                        f"Import doorgevoerd: {totals['created']} aangemaakt, "
                        f"{totals['updated']} gewijzigd, {totals['deleted']} verwijderd.",
                        messages.SUCCESS,
                    )
                    return HttpResponseRedirect(request.path)
            except (TransferError, UnicodeDecodeError) as exc:
                self.message_user(request, str(exc), messages.ERROR)

        return TemplateResponse(request, "admin/kengetallen/transfer.html", context)

    def _export_response(self) -> HttpResponse:
        env = settings.ENVIRONMENT or "export"
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
        response = HttpResponse(export_json(), content_type="application/json")
        response["Content-Disposition"] = (
            f'attachment; filename="kengetallen-{env}-{stamp}.json"'
        )
        return response
