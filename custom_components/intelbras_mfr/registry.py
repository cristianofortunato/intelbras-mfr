"""Pure-Python registry of MFR users, credential identifiers and history.

No fingerprint templates or PIN values are stored here. Physical enrollment
and Zigbee application confirmation belong to the lock and the bridge.
"""
from __future__ import annotations

from datetime import datetime, timezone, date, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re
from uuid import uuid4


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ident(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValueError("ID precisa ser inteiro entre 1 e 65535 (zero nao e valido)")
    return value


def temporary_label(value: str) -> str:
    """Optional local display name. Never a PIN or secret."""
    if not isinstance(value, str):
        raise ValueError("Rotulo precisa ser texto")
    value = value.strip()
    if len(value) > 64 or re.search(r"(?<!\d)\d{6}(?!\d)", value) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Rotulo deve ter ate 64 caracteres imprimiveis")
    return value


def kind_of(value: str) -> str:
    if value not in ("bio", "pin"):
        raise ValueError("Tipo de credencial deve ser 'bio' ou 'pin'")
    return value


class Registry:
    def __init__(self, data=None):
        self.data = data if data is not None else {
            "schema": 1, "generation": 0, "users": {}, "credentials": [],
            "operations": [], "history": [], "user_snapshots": [],
        }
        if self.data.get("schema") != 1:
            raise ValueError("Versao de banco incompatível: nao sobrescrever os dados")
        for key, default in (("users", {}), ("credentials", []),
                             ("operations", []), ("history", []), ("user_snapshots", []), ("temporary_pins", [])):
            self.data.setdefault(key, default)
        self.data.setdefault("generation", 0)
        self.data.setdefault("temporary_next_reference", 1)

    def simplify_default_credential_labels(self):
        """Drop the redundant old default suffix without changing custom names."""
        changed = False
        for row in self.data['credentials']:
            if row['state'] != 'confirmed' or row['generation'] != self.data['generation']:
                continue
            base = f"{'Digital' if row['kind'] == 'bio' else 'PIN'} {row['credential_id']}"
            if row['label'] == base + ' (via Home Assistant)':
                row['label'] = base
                changed = True
        return changed

    def event(self, action: str, **details):
        entry = {"at": now(), "action": action, **details}
        self.data["history"].append(entry)
        return entry

    def user(self, user_id):
        return self.data["users"].get(str(ident(user_id)))

    def register_user(self, user_id: int, name: str):
        user_id = ident(user_id)
        name = name.strip()
        if not name or len(name) > 80:
            raise ValueError("Nome do usuario precisa ter de 1 a 80 caracteres")
        key = str(user_id)
        entry = self.user(user_id)
        if entry is not None:
            if entry["state"] == "retired":
                raise ValueError("Usuario aposentado: ID reservado; nao editar nem reutilizar")
            if entry["name"] != name:
                self.data["user_snapshots"].append({**entry, "snapshot_at": now()})
            entry["name"] = name
            entry["updated_at"] = now()
            self.event("user_label_updated", user_id=user_id, name=name)
        else:
            if self.data.get("released_user_ids", {}).get(key, 0) > datetime.now(timezone.utc).timestamp():
                raise ValueError("Aguarde alguns instantes antes de reutilizar este cadastro")
            entry = {"user_id": user_id, "name": name, "state": "planned",
                     "generation": self.data["generation"], "profile_id": uuid4().hex, "created_at": now(),
                     "updated_at": now()}
            self.data["users"][key] = entry
            self.data.get("released_user_ids", {}).pop(key, None)
            self.event("user_registered_local", user_id=user_id, name=name)
        return entry

    def require_user(self, user_id):
        u = self.user(user_id)
        if u is None:
            raise ValueError(f"Usuario {user_id} nao consta no registro local")
        return u

    def confirm_user(self, user_id):
        u = self.require_user(user_id)
        if u["state"] == "retired":
            raise ValueError("Usuario aposentado: nao pode ser confirmado novamente")
        u["state"] = "confirmed"
        u["generation"] = self.data["generation"]
        u["updated_at"] = now()
        self.event("user_confirmed_on_lock", user_id=user_id,
                   generation=self.data["generation"])
        return u

    def mark_lock_reset(self, confirmation):
        if confirmation != "A FECHADURA FOI LIMPA":
            raise ValueError("Confirmacao explicita obrigatoria")
        # Snapshot ID/name/state before a new network generation changes their meaning.
        for u in self.data["users"].values():
            self.data["user_snapshots"].append({**u, "snapshot_at": now()})
        self.data["generation"] += 1
        for u in self.data["users"].values():
            if u["state"] != "retired":
                u.pop("ha_account_link", None)
                u["state"] = "needs_restore"
                u["updated_at"] = now()
        for c in self.data["temporary_pins"]:
            if c["state"] == "confirmed":
                c["state"] = "needs_restore"
                c["updated_at"] = now()
        for c in self.data["credentials"]:
            if c["state"] == "confirmed":
                c["state"] = "needs_restore"
                c["updated_at"] = now()
        self.event("lock_reset_marked", generation=self.data["generation"])
        return self.data["generation"]

    @staticmethod
    def _policy_fields(mode, start_date, end_date, start_time, end_time, days_mask, *, time_zone=None):
        """Validate policy fields before persistence. Interpret midnight in the configured HA time zone; do not assume inclusive end dates.
        """
        if mode == "permanent":
            return {"mode": "permanent", "start_epoch": 0, "end_epoch": 0,
                    "from_hh": 0, "from_mm": 0, "to_hh": 23, "to_mm": 59,
                    "days_mask": 127}
        if mode != "period":
            raise ValueError("Politica deve ser permanent ou period")
        if isinstance(days_mask, bool) or not isinstance(days_mask, int) or not 1 <= days_mask <= 127:
            raise ValueError("Escolha ao menos um dia da semana")
        try:
            d0 = date.fromisoformat(start_date)
            d1 = date.fromisoformat(end_date)
            t0 = time.fromisoformat(start_time)
            t1 = time.fromisoformat(end_time)
        except (ValueError, TypeError):
            raise ValueError("Datas em AAAA-MM-DD e horarios HH:MM obrigatorios") from None
        if d0 > d1 or (d1-d0).days > 366:
            raise ValueError("Periodo invertido ou maior que 366 dias")
        if (t0.tzinfo is not None or t1.tzinfo is not None or t0 >= t1
                or t0.second or t1.second or t0.microsecond or t1.microsecond):
            raise ValueError("Horario inicial deve ser menor que o final, em minutos")
        if not isinstance(time_zone, str) or not time_zone:
            raise ValueError("Fuso horário do Home Assistant indisponível")
        try:
            tz = ZoneInfo(time_zone)
        except (ZoneInfoNotFoundError, ValueError, OSError) as ex:
            raise ValueError("Fuso horário do Home Assistant inválido") from ex

        def midnight_epoch(day):
            local = datetime.combine(day, time(0))
            candidates = set()
            for fold in (0, 1):
                bound = local.replace(tzinfo=tz, fold=fold)
                utc = bound.astimezone(timezone.utc)
                if utc.astimezone(tz).replace(tzinfo=None) == local:
                    candidates.add(int(utc.timestamp()))
            if len(candidates) != 1:
                raise ValueError("Meia-noite inexistente ou ambígua no fuso do Home Assistant")
            return candidates.pop()

        try:
            e0, e1 = midnight_epoch(d0), midnight_epoch(d1)
        except OverflowError as ex:
            raise ValueError("Data nao representavel no protocolo BE32") from ex
        if not (0 < e0 <= 0xFFFFFFFF and 0 < e1 <= 0xFFFFFFFF):
            raise ValueError("Data nao representavel no protocolo BE32")
        return {"mode": "period", "start_epoch": e0, "end_epoch": e1,
                "from_hh": t0.hour, "from_mm": t0.minute,
                "to_hh": t1.hour, "to_mm": t1.minute, "days_mask": days_mask}

    def preview_user_policy(self, user_id, expected_name, mode,
                            start_date=None, end_date=None,
                            start_time=None, end_time=None, days_mask=None, *, time_zone=None):
        """Validate and encode a CE *preview*. STRICTLY read-only.

        No operation UUID, Registry mutation, MQTT publication or physical
        transmission. The 16 bytes are the exact unencrypted CE body used by
        the existing JS codec. No PIN, name or credential is included on wire.
        """
        user_id = ident(user_id)
        u = self.require_user(user_id)
        # Confirm the exact identity in the current generation.
        if (u["state"] != "confirmed" or u["generation"] != self.data["generation"]
                or u["name"] != expected_name):
            raise ValueError("Selecione uma pessoa confirmada da geracao atual com nome correspondente")
        if not any(c["user_id"] == user_id and c["state"] == "confirmed"
                   and c["generation"] == self.data["generation"] for c in self.data["credentials"]):
            raise ValueError("Pessoa precisa ter ao menos uma credencial confirmada")
        if any(o["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain")
               for o in self.data["operations"]):
            raise ValueError("Existe outra transacao pendente; não preparar a edição de permissões")
        profile = self._policy_fields(mode, start_date, end_date,
                                      start_time, end_time, days_mask, time_zone=time_zone)
        # Policy fields use the fixed wire layout.
        wire = (user_id.to_bytes(2, "big")
                + bytes((1 if profile["mode"] == "period" else 0,))
                + profile["start_epoch"].to_bytes(4, "big")
                + profile["end_epoch"].to_bytes(4, "big")
                + bytes((profile["from_hh"], profile["from_mm"],
                         profile["to_hh"], profile["to_mm"], profile["days_mask"])))
        assert len(wire) == 16
        return {
            "preview_only": True, "transmitted": False, "operation_created": False,
            "user_id": user_id, "expected_name": expected_name,
            "profile": dict(profile), "ce_body_hex": wire.hex(),
            "ce_body_bytes": len(wire),
            "note": ("Permanente usa o perfil canonico seguro (datas zeradas, 00:00-23:59, "
                     "todos os dias)."
                     if profile["mode"] == "permanent" else
                     f"Datas codificadas como meia-noite {time_zone}; minuto final inclusivo "
                     "observado presencialmente; sem campo de segundos. Inclusao exata do ultimo dia ainda requer teste isolado."),
        }

    def user_policy_evidence(self, user_id):
        """Read-only provenance of a policy; never infer physical state from preview.

        ``access_policy`` is written only on correlated CE/00, but older data
        can lack evidence. For that case explicitly report 'unverified' rather
        than silently calling it confirmed. Everything comes from persistent
        Registry records; this helper does not create operations or write data.
        """
        u = self.require_user(user_id)
        gen = self.data["generation"]
        policy = u.get("access_policy")
        op_id = u.get("access_policy_operation_id")
        operations = self.data["operations"]
        historical = next((o for o in reversed(operations)
                           if o.get("id") == op_id), None) if isinstance(op_id, str) else None
        # The persisted, correlated confirmation event is the provenance marker.
        confirmed_event = bool(historical and any(
            e.get("action") == "user_policy_confirmed_on_lock"
            and e.get("operation_id") == op_id
            and e.get("user_id") == u["user_id"]
            and e.get("generation") == historical.get("generation")
            and e.get("profile") == policy
            for e in self.data["history"]))
        valid_link = (isinstance(policy, dict) and
                      historical is not None and
                      historical.get("action") in ("user_policy_edit", "user_create") and
                      historical.get("state") == "confirmed" and
                      historical.get("user_id") == u["user_id"] and
                      historical.get("profile") == policy and confirmed_event)
        current_user = (u.get("state") == "confirmed" and
                        u.get("generation") == gen)
        if policy is None:
            status = "not_recorded"
        elif not current_user or (historical is not None and historical.get("generation") != gen):
            status = "stale"
        elif valid_link:
            status = "confirmed"
        else:
            status = "unverified"
        latest = next((o for o in reversed(operations)
                       if (o.get("action") == "user_policy_edit" or
                           (o.get("action") == "user_create" and "profile" in o))
                       and o.get("user_id") == u["user_id"]
                       and o.get("generation") == gen), None)
        active_states = {"queued", "published", "transport_accepted", "dispatch_uncertain"}
        pending = (latest if latest is not None and latest.get("state") in active_states
                   else None)
        return {
            "status": status,
            "source": (("correlated_cd00" if historical["action"] == "user_create" else "correlated_ce00")
                       if status == "confirmed" else "not_physically_verified"),
            "policy": dict(policy) if isinstance(policy, dict) else None,
            "confirmed_at": (historical.get("updated_at") if status == "confirmed" else None),
            "operation_id": op_id if status == "confirmed" else None,
            "pending": ({"state": pending["state"],
                         "operation_id": pending["id"],
                         "since": pending.get("at")}
                        if pending else None),
            "last_attempt": ({"state": latest.get("state"),
                              "updated_at": latest.get("updated_at")}
                             if latest is not None else None),
        }

    def request_user_policy(self, user_id, expected_name, mode,
                            start_date=None, end_date=None,
                            start_time=None, end_time=None, days_mask=None, *, time_zone=None):
        # Shared validator: the preview and the real operation cannot diverge.
        preview = self.preview_user_policy(user_id, expected_name, mode,
                                           start_date, end_date,
                                           start_time, end_time, days_mask, time_zone=time_zone)
        user_id = preview["user_id"]
        p = preview["profile"]
        op = {"id": uuid4().hex, "action": "user_policy_edit", "user_id": user_id,
              "generation": self.data["generation"], "state": "queued",
              "expected_name": expected_name, "profile": p,
              "at": now(), "updated_at": now()}
        self.data["operations"].append(op)
        self.event("policy_edit_queued", user_id=user_id, operation_id=op["id"])
        return op

    def request_temporary_create(self, mode, start_epoch, end_epoch, days_mask=127,
                                 from_hh=0, from_mm=0, to_hh=23, to_mm=59, label="", *, time_zone=None):
        """Reserve a reference before transmission; never receive or persist PIN values. The reference namespace is separate from user IDs. No automatic retries."""
        if time_zone is not None:
            ZoneInfo(time_zone)
        if mode not in ("one_time", "scheduled"):
            raise ValueError("Modo deve ser one_time ou scheduled")
        ts = int(datetime.now(timezone.utc).timestamp())
        if any(isinstance(v,bool) or not isinstance(v,int) for v in
               (start_epoch,end_epoch,days_mask,from_hh,from_mm,to_hh,to_mm)):
            raise ValueError("Validade e horarios precisam ser numeros inteiros")
        if not (ts-300 <= start_epoch < end_epoch <= ts+31*86400 and end_epoch-start_epoch <= 31*86400):
            raise ValueError("Validade: inicio recente, fim futuro, ate 31 dias")
        if not 1 <= days_mask <= 127 or not 0 <= from_hh <= 23 or not 0 <= to_hh <= 23 or not 0 <= from_mm <= 59 or not 0 <= to_mm <= 59:
            raise ValueError("Mascara ou horarios invalidos")
        if mode == 'scheduled' and from_hh*60+from_mm >= to_hh*60+to_mm:
            raise ValueError("Janela diaria vazia")
        if any(o["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain") for o in self.data["operations"]):
            raise ValueError("Outra transacao pendente. Revisar antes de criar senha")
        from .capacity import require_capacity
        require_capacity(self.data, "temporary", ts)
        label = temporary_label(label)
        ref = self.data["temporary_next_reference"]
        if type(ref) is not int or not 1 <= ref <= 65536:
            raise ValueError("Contador de referências temporárias inválido")
        if ref == 65536:
            from .temporary_reference_lifecycle import reusable_reference
            ref = reusable_reference(self.data)
            if ref is None:
                raise ValueError("Não há referências temporárias disponíveis com revogação confirmada")
        else:
            self.data["temporary_next_reference"] = ref+1
        profile = dict(reference_id=ref, mode=mode,start_epoch=start_epoch,
                       end_epoch=end_epoch, days_mask=days_mask,
                       from_hh=from_hh,from_mm=from_mm,to_hh=to_hh,to_mm=to_mm)
        op = {"id":uuid4().hex,"action":"temporary_create","user_id":0,
              "generation":self.data["generation"],"state":"queued",
              "profile":profile,"label":label,"at":now(),"updated_at":now()}
        if time_zone is not None:
            op["time_zone"] = time_zone
        self.data["operations"].append(op)
        self.event("temporary_create_queued",operation_id=op["id"],reference_id=ref,mode=mode)
        return op

    def request_temporary_delete(self, record_id):
        row = next((x for x in self.data["temporary_pins"] if x["record_id"]==record_id), None)
        if (row is None or row["state"] != "confirmed" or row["generation"] != self.data["generation"]
                or row.get('consumed_at')):
            raise ValueError("Senha temporária confirmada e não consumida não encontrada")
        if any(o["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain") for o in self.data["operations"]):
            raise ValueError("Transacao pendente. Revisar antes de excluir")
        from .temporary_recovery import uncertain_records
        if record_id in uncertain_records(self.data):
            raise ValueError("Resultado anterior desconhecido. Confira a senha na fechadura antes de alterar.")
        profile = {"reference_id":row["reference_id"],"credential_id":row["credential_id"]}
        op={"id":uuid4().hex,"action":"temporary_delete","user_id":0,
            "generation":self.data["generation"],"state":"queued", "record_id":record_id,
            "profile":profile,"at":now(),"updated_at":now()}
        self.data["operations"].append(op)
        self.event("temporary_delete_queued",operation_id=op["id"],record_id=record_id)
        return op

    def request_temporary_delete_retry(self, operation_id, actor):
        """Queue one explicit administrative retry without rewriting the first outcome."""
        from .temporary_recovery import delete_retry_target
        previous = self.operation_for_id(operation_id)
        if not isinstance(actor, str) or not actor:
            raise ValueError('A nova tentativa exige um administrador identificado.')
        row = delete_retry_target(self.data, previous)
        if row is None:
            raise ValueError('Não é seguro repetir esta revogação. Confira a validade e o registro da senha.')
        op = {"id": uuid4().hex, "action": "temporary_delete", "user_id": 0,
              "generation": self.data["generation"], "state": "queued",
              "record_id": row["record_id"],
              "profile": {"reference_id": row["reference_id"], "credential_id": row["credential_id"]},
              "at": now(), "updated_at": now(), "retry_of": previous["id"]}
        self.data["operations"].append(op)
        self.event("temporary_delete_retry_queued", operation_id=op["id"],
                   previous_operation_id=previous["id"], record_id=row["record_id"],
                   reference_id=row["reference_id"], credential_id=row["credential_id"],
                   reviewed_by=actor)
        return op

    def request_temporary_edit(self, record_id, start_epoch, end_epoch, days_mask=127,
                               from_hh=0, from_mm=0, to_hh=23, to_mm=59, *, time_zone=None):
        """Queue a scheduled-PIN edit, without storing PIN or mutating the confirmed row.

        RX1A/01 is required to commit the new schedule; MQTT/ZNP acceptance is not.
        The existing lock PIN must be supplied separately at service dispatch.
        """
        row = next((x for x in self.data["temporary_pins"]
                    if x["record_id"] == record_id), None)
        if (row is None or row["state"] != "confirmed" or
                row["generation"] != self.data["generation"] or
                row["mode"] != "scheduled" or row.get("consumed_at")):
            raise ValueError("Somente senha programada atual e confirmada pode ser editada")
        from .temporary_recovery import uncertain_records
        if record_id in uncertain_records(self.data):
            raise ValueError("Resultado anterior desconhecido. Confira a senha na fechadura antes de alterar.")
        if time_zone is not None:
            ZoneInfo(time_zone)
            if row.get("time_zone") not in (None, time_zone):
                raise ValueError("Fuso original da senha diverge do atual; revise antes de editar")
        ts = int(datetime.now(timezone.utc).timestamp())
        values = (start_epoch, end_epoch, days_mask, from_hh, from_mm, to_hh, to_mm)
        if any(isinstance(v, bool) or not isinstance(v, int) for v in values):
            raise ValueError("Validade e horarios devem ser inteiros")
        if not ((start_epoch == row["start_epoch"] or start_epoch >= ts-300)
                and start_epoch < end_epoch and ts < end_epoch <= ts+31*86400
                and end_epoch-start_epoch <= 31*86400):
            raise ValueError("Validade da edicao: fim futuro ate 31 dias e inicio valido")
        if not (1 <= days_mask <= 127 and 0 <= from_hh <= 23 and 0 <= to_hh <= 23
                and 0 <= from_mm <= 59 and 0 <= to_mm <= 59
                and from_hh*60+from_mm < to_hh*60+to_mm):
            raise ValueError("Rotina e horarios invalidos")
        if any(op["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain")
               for op in self.data["operations"]):
            raise ValueError("Outra transacao pendente; nao editar agora")
        profile = dict(reference_id=row["reference_id"], credential_id=row["credential_id"],
                       mode="scheduled", start_epoch=start_epoch, end_epoch=end_epoch,
                       days_mask=days_mask, from_hh=from_hh, from_mm=from_mm,
                       to_hh=to_hh, to_mm=to_mm)
        op = {"id": uuid4().hex, "action": "temporary_edit", "user_id": 0,
              "record_id": record_id, "generation": self.data["generation"],
              "state": "queued", "profile": profile, "at": now(), "updated_at": now()}
        if time_zone is not None:
            op["time_zone"] = time_zone
        self.data["operations"].append(op)
        self.event("temporary_edit_queued", operation_id=op["id"],
                   record_id=record_id, reference_id=row["reference_id"])
        return op

    def apply_transport_event(self, payload: dict, expected_ieee: str):
        """Only the extension may announce an accepted local ZNP SRSP.

        This is transport-level evidence, NEVER evidence of a created PIN. A
        retained/old/duplicated acknowledgement cannot advance another op.
        HA MQTT callback separately rejects retained publications.
        """
        if not isinstance(payload, dict) or payload.get("event") != "transport_accepted":
            return False
        if (not isinstance(expected_ieee, str) or
                not isinstance(payload.get("ieee_addr"), str) or
                payload["ieee_addr"].lower() != expected_ieee.lower()):
            return False
        op = self.operation_for_id(payload.get("operation_id"))
        if op is None or op["state"] not in ("queued", "published", "dispatch_uncertain") or op["generation"] != self.data["generation"]:
            return False
        if op["action"] not in ("temporary_create", "temporary_delete", "temporary_edit"):
            return False
        if payload.get("operation") != op["action"]:
            return False
        try:
            observed = datetime.fromisoformat(payload["observed_at"].replace("Z", "+00:00"))
            started = datetime.fromisoformat(op["at"])
            current = datetime.now(timezone.utc)
            if not all((started.tzinfo, observed.tzinfo)) or not (
                    0 <= (current-started).total_seconds() <= 120 and
                    -2 <= (observed-started).total_seconds() <= 120 and
                    -5 <= (current-observed).total_seconds() <= 45):
                return False
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return False
        self.set_operation_state(op["id"], "transport_accepted", "ZNP aceitou SRSP=0; aguardando resposta da fechadura")
        return True

    def apply_temporary_event(self, payload:dict, expected_ieee:str):
        """Consume one correlated RX18/RX19/RX1A without storing PINs or raw RX."""
        if not isinstance(payload,dict) or payload.get("application_confirmed") is not True or \
           (not isinstance(payload.get("ieee_addr"),str) or payload["ieee_addr"].lower()!=expected_ieee.lower()):
            return False
        event=payload.get("event")
        if event not in ("temporary_created","temporary_deleted","temporary_edited"):
            return False
        recovered = "recovered_evidence" in payload
        if recovered and (payload["recovered_evidence"] is not True
                or event not in ("temporary_created", "temporary_deleted", "temporary_edited")
                or self.data.get("bound_lock_ieee") != expected_ieee.lower()):
            return False
        op=self.operation_for_id(payload.get("operation_id"))
        if op is None or op["generation"] != self.data["generation"]:
            return False
        from .temporary_recovery import (PENDING, RESPONSE_WINDOW, CONFIRMATION_DELIVERY_WINDOW,
                                         creation_access_seen)
        if op["state"] not in PENDING and op["state"] != "inconclusive":
            return False
        expected_action = {"temporary_created": "temporary_create",
                           "temporary_deleted": "temporary_delete",
                           "temporary_edited": "temporary_edit"}[event]
        if op["action"] != expected_action:
            return False
        # A one-time code may have been consumed while either service was offline.
        if recovered and event == "temporary_created" and op["profile"].get("mode") != "scheduled":
            return False
        try:
            ref=ident(payload.get("reference_id"));cid=ident(payload.get("credential_id"))
            observed=datetime.fromisoformat(payload["observed_at"].replace("Z","+00:00"))
            started=datetime.fromisoformat(op["at"])
            current=datetime.now(timezone.utc)
            if not all((started.tzinfo, observed.tzinfo)):
                return False
            age = (current-started).total_seconds()
            rx_age = (current-observed).total_seconds()
            if not (-2 <= (observed-started).total_seconds() <= RESPONSE_WINDOW):
                return False
            normal = (not recovered and op["state"] in PENDING and 0 <= age <= RESPONSE_WINDOW
                      and -5 <= rx_age <= 45)
            if not normal:
                # A delayed delivery must preserve the original response time
                # and must not override a newer temporary transaction.
                if (not 0 <= age <= CONFIRMATION_DELIVERY_WINDOW or
                        not -5 <= rx_age <= CONFIRMATION_DELIVERY_WINDOW):
                    return False
                index = self.data["operations"].index(op)
                if any(other["generation"] == op["generation"] and
                       other["action"].startswith("temporary_")
                       for other in self.data["operations"][index+1:]):
                    return False
        except (TypeError,ValueError,OverflowError,KeyError,AttributeError):
            return False
        if op["profile"]["reference_id"]!=ref:return False
        if event=="temporary_created":
            # An observed access may already have consumed an unconfirmed code.
            # Do not advertise it as available without resolving that uncertainty.
            if (op['profile']['mode'] == 'one_time' and
                    creation_access_seen(self.data, op['id'], cid)):
                return False
            if any(x["reference_id"]==ref and x["state"] != "retired"
                   for x in self.data["temporary_pins"]):return False
            # References are reserved locally; the lock can reuse credential IDs.
            # Bind removal to both IDs and audit one-time consumption separately.
            p=op["profile"]
            row={"record_id":uuid4().hex,"reference_id":ref,"credential_id":cid,
                 "generation":op["generation"],"state":"confirmed","mode":p["mode"],
                 "start_epoch":p["start_epoch"],"end_epoch":p["end_epoch"],
                 "days_mask":p["days_mask"],"from_hh":p["from_hh"],"from_mm":p["from_mm"],
                 "to_hh":p["to_hh"],"to_mm":p["to_mm"], "label": op.get("label", ""),
                 "created_at":now(),"updated_at":now()}
            if "time_zone" in op:
                row["time_zone"] = op["time_zone"]
            self.data["temporary_pins"].append(row)
            op["record_id"] = row["record_id"]
            self.event("temporary_created_confirmed",record_id=row["record_id"],
                       operation_id=op["id"],reference_id=ref,credential_id=cid)
        elif event == "temporary_edited":
            if cid != op["profile"]["credential_id"]:
                return False
            row = next((x for x in self.data["temporary_pins"]
                        if x["record_id"] == op["record_id"] and x["state"] == "confirmed"
                        and x["generation"] == op["generation"]
                        and x["reference_id"] == ref and x["credential_id"] == cid
                        and x["mode"] == "scheduled"), None)
            if row is None:
                return False
            for key in ("start_epoch", "end_epoch", "days_mask", "from_hh", "from_mm", "to_hh", "to_mm"):
                row[key] = op["profile"][key]
            if "time_zone" in op:
                row["time_zone"] = op["time_zone"]
            row["updated_at"] = now()
            self.event("temporary_edited_confirmed", record_id=row["record_id"],
                       operation_id=op["id"], reference_id=ref, credential_id=cid)
        else:
            if cid!=op["profile"]["credential_id"]:return False
            row=next((x for x in self.data["temporary_pins"]
                      if x["record_id"]==op["record_id"] and x["state"]=="confirmed"
                      and x["generation"]==op["generation"]
                      and x["reference_id"]==ref and x["credential_id"]==cid),None)
            if row is None:return False
            row["state"]="retired";row["retired_at"]=now();row["updated_at"]=now()
            self.event("temporary_deleted_confirmed",record_id=row["record_id"],
                       operation_id=op["id"],reference_id=ref,credential_id=cid)
        if op["state"] == "inconclusive":
            op["state"] = "confirmed"
            op["updated_at"] = now()
            op["detail"] = {"temporary_created": "Cadastro confirmado por resposta física entregue com atraso",
                            "temporary_edited": "Edição confirmada por resposta física entregue com atraso",
                            "temporary_deleted": "Revogação confirmada por resposta física entregue com atraso"}[event]
            self.event("operation_state", operation_id=op["id"], state="confirmed")
        else:
            self.set_operation_state(op["id"], "confirmed", "RX18/19/1A status=01 correlacionado")
        return True

    def review_temporary_absent(self, operation_id, actor):
        """Record an administrator's independent verification of absence, not a lock ACK."""
        from .temporary_recovery import ACTIONS, PENDING, unresolved, is_delete_retry
        op = self.operation_for_id(operation_id)
        if op is None or op not in unresolved(self.data):
            raise ValueError('Esta pendência não está mais disponível para revisão.')
        if not isinstance(actor, str) or not actor:
            raise ValueError('A revisão exige um administrador identificado.')
        if any(other['state'] in PENDING for other in self.data['operations']):
            raise ValueError('Aguarde a conclusão das operações em andamento.')
        ref = op['profile']['reference_id']
        index = self.data['operations'].index(op)
        if any(other['generation'] == op['generation'] and other['action'] in ACTIONS
               and other['profile'].get('reference_id') == ref
               and not (other['state'] in ('failed', 'cancelled') and is_delete_retry(other, op))
               for other in self.data['operations'][index+1:]):
            raise ValueError('Existe uma operação posterior para esta senha. Revise o inventário.')
        row = None
        if op['action'] == 'temporary_create':
            if op.get('record_id') or any(r['generation'] == op['generation']
                    and r['reference_id'] == ref and r['state'] != 'retired'
                    for r in self.data['temporary_pins']):
                raise ValueError('Há um registro associado à senha. Revise o inventário.')
        else:
            rows = [r for r in self.data['temporary_pins'] if r['record_id'] == op.get('record_id')
                    and r['generation'] == op['generation'] and r['reference_id'] == ref
                    and r['credential_id'] == op['profile'].get('credential_id')
                    and r['state'] == 'confirmed']
            if len(rows) != 1:
                raise ValueError('O registro original da senha não corresponde à pendência.')
            row = rows[0]
        timestamp = now()
        if row is not None:
            row.update(state='retired', retired_at=timestamp, updated_at=timestamp,
                       retirement_source='administrator_verified_absent', dashboard_history_cleared=False)
        op.update(state='reviewed_absent', updated_at=timestamp,
                  detail='Ausência da senha verificada pelo administrador; sem confirmação automática',
                  reviewed_by=actor)
        self.event('temporary_absence_reviewed', operation_id=op['id'],
                   record_id=op.get('record_id'), reference_id=ref,
                   generation=op['generation'], reviewed_by=actor)
        return op

    def review_temporary_consumed(self, record_id, actor, expected_updated_at):
        """Record independent administrative verification, without a radio command."""
        from .temporary_recovery import PENDING, uncertain_records
        if not isinstance(actor, str) or not actor:
            raise ValueError('A revisão exige um administrador identificado.')
        if any(op['state'] in PENDING for op in self.data['operations']):
            raise ValueError('Aguarde a conclusão das operações em andamento.')
        rows = [r for r in self.data['temporary_pins'] if r['record_id'] == record_id
                and r['generation'] == self.data['generation'] and r['state'] == 'confirmed'
                and r['mode'] == 'one_time' and not r.get('consumed_at')
                and r.get('updated_at') == expected_updated_at]
        if len(rows) != 1 or record_id in uncertain_records(self.data):
            raise ValueError('A senha mudou ou precisa de outra revisão.')
        row = rows[0]
        stamp = now()
        row.update(consumed_at=stamp, updated_at=stamp, consumption_source='administrator_verified_consumed',
                   dashboard_history_cleared=False)
        self.event('temporary_consumption_reviewed', record_id=record_id, reference_id=row['reference_id'],
                   credential_id=row['credential_id'], generation=row['generation'], reviewed_by=actor)
        return row

    def set_temporary_label(self, record_id: str, label: str):
        """Local metadata only. No Zigbee TX; retired/expired labels are editable."""
        if not isinstance(record_id, str) or not re.fullmatch(r"[0-9a-f]{32}", record_id):
            raise ValueError("Identificador de registro invalido")
        row = next((r for r in self.data["temporary_pins"]
                    if r["record_id"] == record_id), None)
        if row is None:
            raise ValueError("Registro de senha temporaria nao encontrado")
        label = temporary_label(label)
        if label != row.get("label", ""):
            row["label"] = label
            row["updated_at"] = now()
            self.event("temporary_label_updated", record_id=record_id,
                       reference_id=row["reference_id"], label=label)
        return row

    def resolve_temporary_access(self, payload: dict, tz_name: str | None = None, *, clock_observation=None, model_id=None, recovery=False) -> dict:
        """Correlate *live* temporary access with local metadata conservatively.

        Never trust the access_ref_be32 as a Registry reference: observed frames
        reuse credential IDs and that field's exact semantics are not proven.
        A collision in time/credential means ambiguity, never a guessed label.
        Consumption is a local deduction, NOT lock-confirmed physical removal.
        """
        empty = {"status": "unmatched"}
        if not isinstance(payload, dict) or payload.get("event") != "access" or payload.get("method") != "temporary_pin":
            return empty
        try:
            cid = ident(payload.get("credential_id"))
            observed = datetime.fromisoformat(payload["observed_at"].replace("Z", "+00:00"))
            if observed.tzinfo is None:
                return empty
            timestamp = int(observed.timestamp())
            # Keep the live replay window; only the validated recovery path
            # accepts a delayed observation from the durable queue.
            age = (datetime.now(timezone.utc) - observed).total_seconds()
            if (recovery and not -2 <= age <= 86400) or (not recovery and abs(age) > 300):
                return empty
            local = observed.astimezone(ZoneInfo(tz_name))
        except (ValueError, TypeError, OverflowError, KeyError, AttributeError, OSError):
            return empty
        wd = local.weekday()  # Monday=0, mask bit0 = Monday.
        mins = local.hour * 60 + local.minute
        gen = self.data["generation"]
        from .temporary_recovery import (ACTIONS, PENDING, unresolved, observe_creation_access,
                                         creation_no_longer_competes, creation_excluded_by_slot_cycle)
        if recovery:
            # A crash after the Registry commit but before the journal commit
            # must not consume a different credential or erase attribution.
            prior = [h for h in self.data['history'] if h.get('action') == 'temporary_access_correlated'
                     and h.get('credential_id') == cid and h.get('observed_at') == payload['observed_at']]
            if prior:
                if len(prior) != 1:
                    return empty
                h = prior[0]
                records = [r for r in self.data['temporary_pins']
                           if r.get('record_id') == h.get('record_id') and r.get('reference_id') == h.get('reference_id')
                           and r.get('credential_id') == cid]
                if len(records) != 1:
                    return empty
                r = records[0]
                return {"status":"identified", "record_id":r['record_id'], "reference_id":r['reference_id'],
                        "credential_id":cid, "mode":r['mode'], "label":h.get('label','')}
        if observe_creation_access(self, cid, observed):
            return empty
        if any(op['generation'] == gen and op['state'] in PENDING and op['action'] in ACTIONS
               and (op['action'] == 'temporary_create' or op['profile'].get('credential_id') == cid)
               for op in self.data['operations']):
            return empty
        unknown = unresolved(self.data)
        if any(op['action'] != 'temporary_create' and op['profile'].get('credential_id') == cid
               for op in unknown):
            return empty
        candidates = []
        uncertain_zone = False
        for row in self.data["temporary_pins"]:
            if row.get("credential_id") != cid or row.get("generation") != gen:
                continue
            from .access_classifier import parse_time
            created = parse_time(row.get('created_at'))
            if created is None or observed < created:
                continue
            if recovery:
                consumed = parse_time(row.get('consumed_at'))
                if consumed is not None and consumed <= observed:
                    continue
                updated = parse_time(row.get('updated_at'))
                # A record changed after this observation could have had
                # different validity or ownership at the time of access.
                if updated is None or updated > observed:
                    return empty
            if row.get("state") != "confirmed":
                continue
            start, end = row.get("start_epoch"), row.get("end_epoch")
            if not isinstance(start, int) or not isinstance(end, int) or not start <= timestamp <= end:
                continue
            if row.get("mode") == "one_time":
                # A previously identified use cannot identify a new access.
                if row.get("consumed_at"):
                    continue
            elif row.get("mode") == "scheduled":
                if row.get("time_zone") not in (None, tz_name):
                    uncertain_zone = True
                    continue
                try:
                    if not (int(row.get("days_mask", 0)) & (1 << wd)):
                        continue
                    lo = int(row.get("from_hh", 0)) * 60 + int(row.get("from_mm", 0))
                    hi = int(row.get("to_hh", 0)) * 60 + int(row.get("to_mm", 0))
                except (TypeError, ValueError):
                    continue
                if not lo <= mins <= hi:
                    continue
            else:
                continue
            candidates.append(row)
        if uncertain_zone:
            return empty  # a competing schedule cannot be safely ruled out
        if len(candidates) > 1:
            return {"status": "ambiguous", "candidate_count": len(candidates)}
        if not candidates:
            return empty
        row = candidates[0]
        if any(op['action'] == 'temporary_create'
               and not creation_no_longer_competes(op, observed, tz_name, clock_observation)
               and not (model_id == '4UYLTLTE' and creation_excluded_by_slot_cycle(self.data, op, row, observed))
               for op in unknown):
            return empty
        result = {"status": "identified", "record_id": row["record_id"],
                  "reference_id": row["reference_id"], "credential_id": cid,
                  "mode": row["mode"], "label": row.get("label", "")}
        # Deduplicate exactly repeated bridge events even across restarts.
        if not any(h.get("action") == "temporary_access_correlated" and
                   h.get("record_id") == row["record_id"] and
                   h.get("observed_at") == payload["observed_at"]
                   for h in self.data["history"][-100:]):
            self.event("temporary_access_correlated", record_id=row["record_id"],
                       reference_id=row["reference_id"], credential_id=cid,
                       label=row.get("label", ""), observed_at=payload["observed_at"],
                       match_basis="unique_credential_and_active_window")
            if row["mode"] == "one_time":
                row["consumed_at"] = payload["observed_at"]
                row["consumption_source"] = "access_inferred_unique_match"
                row["updated_at"] = now()
        return result

    def prepare_user_create(self, user_id, name, mode, start_date=None, end_date=None,
                            start_time=None, end_time=None, days_mask=None, *, time_zone=None):
        """Reserve a new local profile and its CD policy as one transaction."""
        uid = ident(user_id)
        name = name.strip()
        if not name or len(name) > 80:
            raise ValueError("Nome invalido")
        if self.data.get("released_user_ids", {}).get(str(uid), 0) > datetime.now(timezone.utc).timestamp():
            raise ValueError("Aguarde alguns instantes antes de reutilizar este cadastro")
        if self.user(uid) is not None or any(u["state"] != "retired" and u["name"].strip().casefold() == name.casefold()
                                              for u in self.data["users"].values()):
            raise ValueError("ID ou nome ja reservado no Registry; atualize a selecao")
        if any(o["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain")
               for o in self.data["operations"]):
            raise ValueError("Existe outra transacao pendente")
        profile = self._policy_fields(mode, start_date, end_date, start_time, end_time, days_mask, time_zone=time_zone)
        self.register_user(uid, name)
        op = self.request("user_create", uid)
        op["profile"] = profile
        return op

    def request(self, action: str, user_id: int):
        if action not in ("user_create", "enroll_bio", "enroll_pin"):
            raise ValueError("Operacao nao permitida")
        u = self.require_user(user_id)
        if u["state"] == "retired":
            raise ValueError("Usuario aposentado: ID reservado")
        if action == "user_create":
            if u["state"] == "confirmed" and u["generation"] == self.data["generation"]:
                raise ValueError("Usuario ja confirmado; nao recriar sem restauracao explicita")
        elif u["state"] != "confirmed" or u["generation"] != self.data["generation"]:
            raise ValueError("Crie e confirme o usuario na fechadura ANTES de cadastrar credenciais")
        # The bridge correlates one last TX, not one TX per user. Use the
        # same persistent interlock as temporary PINs and CE, including after
        # a restart. An uncertain operation needs review, not a new command.
        if any(o["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain")
               for o in self.data["operations"]):
            raise ValueError("Existe outra transacao pendente; revisar antes de cadastrar")
        if action in ("enroll_bio", "enroll_pin"):
            from .capacity import require_capacity
            require_capacity(self.data, action.removeprefix("enroll_"))
        op = {"id": uuid4().hex, "action": action, "user_id": ident(user_id),
              "generation": self.data["generation"], "state": "queued",
              "at": now(), "updated_at": now()}
        self.data["operations"].append(op)
        self.event("operation_queued", operation_id=op["id"], operation=action,
                   user_id=user_id)
        return op

    def set_operation_state(self, operation_id: str, state: str, detail: str = ""):
        if state not in ("published", "dispatch_uncertain", "transport_accepted", "failed", "confirmed", "cancelled", "inconclusive"):
            raise ValueError("Estado de operacao invalido")
        op = next((item for item in self.data["operations"] if item["id"] == operation_id), None)
        if op is None:
            raise ValueError("Operacao nao encontrada")
        if op["state"] in ("confirmed", "failed", "cancelled", "inconclusive", "reviewed_absent"):
            raise ValueError("Operacao finalizada nao pode ser alterada")
        if state == "inconclusive":
            from .temporary_recovery import ACTIONS, PENDING
            if op["action"] not in ACTIONS or op["state"] not in PENDING:
                raise ValueError("Operação não elegível para recuperação temporária")
        if state == "published" and op["state"] != "queued":
            raise ValueError("Somente operacao enfileirada pode virar publicada")
        if state == "transport_accepted" and op["state"] not in ("queued", "published", "dispatch_uncertain"):
            raise ValueError("Aceite do ZNP exige transacao ainda pendente")
        if state == "dispatch_uncertain" and op["state"] != "queued":
            raise ValueError("Estado incerto so pode partir de operacao enfileirada")
        op["state"] = state
        op["updated_at"] = now()
        if detail:
            op["detail"] = detail[:180]
        self.event("operation_state", operation_id=op["id"], state=state)
        return op

    def _latest_operation(self, action: str, user_id: int):
        for op in reversed(self.data["operations"]):
            if (op["action"] == action and op["user_id"] == user_id
                    and op["generation"] == self.data["generation"]
                    and op["state"] == "published"):
                return op
        return None

    def finish_user_operation(self, user_id: int):
        op = self._latest_operation("user_create", user_id)
        self.confirm_user(user_id)
        if op:
            self.set_operation_state(op["id"], "confirmed", "verificado pelo operador")
        return op

    def default_credential_label(self, user_id: int, kind: str) -> str:
        """Name a new access by its owner and modality, not the radio slot.

        Count only current confirmed credentials. Preserve existing labels,
        including custom ones, and never introduce a duplicate default name.
        Called under the registry lock while consuming the enrollment result.
        """
        user_id, kind = ident(user_id), kind_of(kind)
        rows = [c for c in self.data["credentials"]
                if c["user_id"] == user_id and c["kind"] == kind
                and c["state"] == "confirmed" and c["generation"] == self.data["generation"]]
        prefix = "Digital" if kind == "bio" else "PIN"
        occupied = {c["label"].strip().casefold() for c in rows}
        n = len(rows) + 1
        while f"{prefix} {n}".casefold() in occupied:
            n += 1
        return f"{prefix} {n}"

    def confirm_credential(self, user_id: int, credential_id: int, kind: str,
                           label: str = "", previous_record: str | None = None):
        user_id, credential_id, kind = ident(user_id), ident(credential_id), kind_of(kind)
        u = self.require_user(user_id)
        if u["state"] != "confirmed" or u["generation"] != self.data["generation"]:
            raise ValueError("Usuario ainda nao confirmado na geracao atual")
        label = label.strip()
        if len(label) > 80:
            raise ValueError("Rotulo excede 80 caracteres")
        for c in self.data["credentials"]:
            if (c["user_id"], c["kind"], c["credential_id"], c["generation"], c["state"]) == (
                    user_id, kind, credential_id, self.data["generation"], "confirmed"):
                raise ValueError("Credencial ja registrada como confirmada")
        if previous_record is not None:
            orig = next((c for c in self.data["credentials"] if c["record_id"] == previous_record), None)
            if orig is None or orig["user_id"] != user_id or orig["kind"] != kind:
                raise ValueError("Registro antigo nao existe ou pertence a outro usuario/tipo")
            if orig["generation"] == self.data["generation"]:
                raise ValueError("Registro anterior deve pertencer a geracao antiga")
        row = {"record_id": uuid4().hex, "user_id": user_id,
               "user_name_at_registration": u["name"],
               "credential_id": credential_id, "kind": kind,
               "label": label, "state": "confirmed",
               "generation": self.data["generation"],
               "previous_record": previous_record, "created_at": now(),
               "updated_at": now()}
        self.data["credentials"].append(row)
        self.event("credential_confirmed_on_lock", user_id=user_id,
                   kind=kind, credential_id=credential_id,
                   record_id=row["record_id"], generation=row["generation"])
        op = self._latest_operation("enroll_bio" if kind == "bio" else "enroll_pin", user_id)
        if op:
            self.set_operation_state(op["id"], "confirmed", "credencial verificada fisicamente")
        return row

    def set_credential_label(self, record_id, expected_label, label):
        if not isinstance(label, str) or not 0 < len(label.strip()) <= 80:
            raise ValueError('Nome do acesso inválido')
        gen = self.data['generation']
        matches = [c for c in self.data['credentials'] if c.get('record_id') == record_id
                   and c['state'] == 'confirmed' and c['generation'] == gen
                   and c['kind'] in ('bio', 'pin')]
        if len(matches) != 1:
            raise ValueError('Acesso indisponível')
        row = matches[0]
        owner = self.user(row['user_id'])
        if (owner is None or owner['state'] != 'confirmed' or owner['generation'] != gen
                or row['label'] != expected_label):
            raise ValueError('O acesso mudou. Abra novamente.')
        if row['label'] != label.strip():
            row['label'] = label.strip()
            self.event('credential_label_updated', record_id=record_id, user_id=row['user_id'], label=row['label'])
        return row

    def clear_display_history(self, kind, now_epoch):
        """Dismiss display history; retain identity, tombstones and protocol evidence."""
        if kind == 'retired_users':
            rows = [u for u in self.data['users'].values() if u['state'] == 'retired']
        elif kind == 'temporary':
            rows = [r for r in self.data['temporary_pins'] if r['state'] == 'retired' or
                    (r['state'] == 'confirmed' and (r.get('consumed_at') or (type(r.get('end_epoch')) is int and now_epoch > r['end_epoch'])))]
        else:
            raise ValueError('Histórico inválido')
        rows = [r for r in rows if not r.get('dashboard_history_cleared')]
        for row in rows:
            row['dashboard_history_cleared'] = True
        return len(rows)

    def set_credential_emergency(self, record_id: str, enabled: bool):
        """Resolve immutable record, independently of shared frontend selectors."""
        if type(enabled) is not bool:
            raise ValueError("Marcacao de emergencia deve ser booleana")
        gen = self.data["generation"]
        matches = [c for c in self.data["credentials"] if c.get("record_id") == record_id
                   and c["state"] == "confirmed" and c["generation"] == gen
                   and c["kind"] in ("pin", "bio")]
        if len(matches) != 1:
            raise ValueError("Credencial nao esta confirmada na geracao atual")
        row = matches[0]
        u = self.user(row["user_id"])
        if (u is None or u["state"] != "confirmed" or u["generation"] != gen):
            raise ValueError("Pessoa nao esta disponivel na geracao atual")
        # Do not enable a signal that cannot be uniquely attributed on access.
        # Disabling is always allowed for a uniquely selected record.
        if enabled and sum(c["state"] == "confirmed" and c["generation"] == gen
                           and c["kind"] == row["kind"] and c["credential_id"] == row["credential_id"]
                           for c in self.data["credentials"]) != 1:
            raise ValueError("ID de credencial ambiguo; nao e possivel sinalizar com seguranca")
        if (row.get("emergency") is True) == enabled:
            return row, False
        at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        row["emergency"] = enabled
        row["emergency_since"] = at if enabled else None
        row["updated_at"] = at
        self.event("credential_emergency_updated", record_id=row["record_id"],
                   user_id=u["user_id"], kind=row["kind"], enabled=enabled)
        return row, True

    def retire_credential(self, record_id: str):
        row = next((x for x in self.data["credentials"] if x["record_id"] == record_id), None)
        if row is None:
            raise ValueError("Credencial nao encontrada")
        if row["state"] == "retired":
            raise ValueError("Credencial ja retirada do registro")
        row["state"] = "retired"
        row["updated_at"] = now()
        self.event("credential_retired_locally", record_id=record_id)
        return row

    def retire_user_local(self, user_id: int, expected_name: str, expected_generation: int,
                          confirmation: str) -> bool:
        """Tombstone a physically removed user. Does NOT transmit or erase audit history.

        Caller must have independently verified the physical deletion result.
        Keep the retired record only until the durable coordinator is released;
        the lifecycle module then removes it and briefly quarantines the ID.
        """
        user_id = ident(user_id)
        if confirmation != "EXCLUSAO FISICA CONFIRMADA":
            raise ValueError("Confirmacao explicita da exclusao fisica obrigatoria")
        if not isinstance(expected_generation, int) or isinstance(expected_generation, bool) or expected_generation < 0:
            raise ValueError("Geracao invalida")
        if expected_generation != self.data["generation"]:
            raise ValueError("Geracao mudou: consulte o registro antes de aposentar")
        u = self.require_user(user_id)
        if u["name"] != expected_name or u["generation"] != expected_generation:
            raise ValueError("Identidade ou geracao divergente; nenhum registro alterado")
        if u["state"] == "retired":
            return False  # Idempotent; a second call never changes history again.
        if u["state"] != "confirmed":
            raise ValueError("Somente perfil confirmado pode ser aposentado apos exclusao fisica")
        if any(op["user_id"] == user_id and op["generation"] == expected_generation
               and op["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain") for op in self.data["operations"]):
            raise ValueError("Existe operacao pendente: nao aposentar")
        timestamp = now()
        rows = [c for c in self.data["credentials"] if c["user_id"] == user_id
                and c["generation"] == expected_generation and c["state"] == "confirmed"]
        # Preserve immutable snapshots for historical inspection and audit.
        self.data["user_snapshots"].append({**u, "snapshot_at": timestamp,
                                            "snapshot_reason": "physical_deletion_confirmed"})
        u.pop("ha_account_link", None)
        u["state"] = "retired"
        u["updated_at"] = timestamp
        u["retired_at"] = timestamp
        for c in rows:
            c["state"] = "retired"
            c["updated_at"] = timestamp
            c["retired_at"] = timestamp
        self.event("user_retired_locally_after_physical_confirmation", user_id=user_id,
                   name=u["name"], generation=expected_generation,
                   retired_credential_records=len(rows),
                   evidence="confirmed_cf00_external_v39")
        return True

    def operation_for_id(self, operation_id):
        if not isinstance(operation_id, str) or not __import__("re").fullmatch(r"[a-f0-9]{32}", operation_id):
            return None
        return next((op for op in self.data["operations"] if op["id"] == operation_id), None)

    def close_ha_operation(self, operation_id, state, reason):
        if state not in ("failed", "cancelled"):
            raise ValueError("Fechamento precisa ser failed/cancelled")
        op = self.operation_for_id(operation_id)
        if op is None:
            raise ValueError("Operacao desconhecida")
        if op["state"] in ("failed", "cancelled"):
            return False
        if op["state"] in ("confirmed", "inconclusive", "reviewed_absent"):
            return False  # Preserve physical evidence and unresolved outcomes.
        self.set_operation_state(operation_id, state, reason)
        return True

    def apply_application_event(self, payload: dict, expected_ieee: str):
        """Atomically consume ONE recent lock application result with a TX nonce.

        The nonce was minted before TX by this Registry; the bridge echoes it
        ONLY for a physically correlated response. It is NOT a wire field.
        No nonce, wrong nonce, finished op or replay: no state mutation.
        """
        if not isinstance(payload, dict) or payload.get("application_confirmed") is not True:
            return False
        if not isinstance(payload.get("ieee_addr"), str) or payload["ieee_addr"].lower() != expected_ieee.lower():
            return False
        event_name = payload.get("event")
        if event_name not in ("user_created", "credential_created", "user_policy_updated"):
            return False
        op = self.operation_for_id(payload.get("operation_id"))
        if op is None or op["state"] != "published" or op["generation"] != self.data["generation"]:
            return False
        try:
            uid = ident(payload.get("user_id"))
            started = datetime.fromisoformat(op["at"])
            observed_raw = payload.get("observed_at")
            if not isinstance(observed_raw, str):
                return False
            observed = datetime.fromisoformat(observed_raw.replace("Z", "+00:00"))
            current = datetime.now(timezone.utc)
            if started.tzinfo is None or observed.tzinfo is None:
                return False
            # Three distinct bounded clocks: begin -> now, begin -> RX, RX -> now.
            if not (0 <= (current - started).total_seconds() <= 120):
                return False
            if not (-2 <= (observed - started).total_seconds() <= 120):
                return False
            if not (-5 <= (current - observed).total_seconds() <= 45):
                return False
        except (ValueError, TypeError, OverflowError):
            return False
        if uid != op["user_id"]:
            return False
        if event_name == "user_created":
            if op["action"] != "user_create":
                return False
            if "profile" in op and (payload.get("profile") != op["profile"] or
                    not isinstance(payload.get("profile"), dict) or
                    any(type(v) is not int for k, v in payload["profile"].items() if k != "mode")):
                return False
        elif event_name == "user_policy_updated":
            if (op["action"] != "user_policy_edit" or
                payload.get("profile") != op.get("profile")):
                return False
            u = self.user(uid)
            if (u is None or u["state"] != "confirmed" or
                u["generation"] != self.data["generation"] or
                u["name"] != op.get("expected_name")):
                return False
        else:
            try:
                kind = kind_of(payload.get("kind"))
                cred_id = ident(payload.get("credential_id"))
            except ValueError:
                return False
            if op["action"] != ("enroll_bio" if kind == "bio" else "enroll_pin"):
                return False
        try:
            if event_name == "user_created":
                self.finish_user_operation(uid)
                if "profile" in op:
                    u = self.user(uid)
                    u["access_policy"] = dict(op["profile"])
                    u["access_policy_operation_id"] = op["id"]
                    u["updated_at"] = now()
                    self.event("user_policy_confirmed_on_lock", user_id=uid,
                               generation=op["generation"], operation_id=op["id"],
                               profile=dict(op["profile"]))
            elif event_name == "user_policy_updated":
                u = self.user(uid)
                self.data["user_snapshots"].append({**u, "snapshot_at": now(),
                                                     "snapshot_reason": "policy_changed"})
                u["access_policy"] = dict(op["profile"])
                u["access_policy_operation_id"] = op["id"]
                u["updated_at"] = now()
                self.set_operation_state(op["id"], "confirmed", "eco completo CE/00")
                self.event("user_policy_confirmed_on_lock", user_id=uid,
                           generation=op["generation"], operation_id=op["id"],
                           profile=dict(op["profile"]))
            else:
                label = payload.get("label") if "label" in payload else self.default_credential_label(uid, kind)
                if not isinstance(label, str):
                    return False
                row = self.confirm_credential(uid, cred_id, kind, label)
                # Link only the physically correlated enrollment operation.
                op["record_id"] = row["record_id"]
        except ValueError:
            return False
        return True

    def summary(self):
        gen = self.data["generation"]
        active_users = [u for u in self.data["users"].values()
                        if u["state"] == "confirmed" and u["generation"] == gen]
        active_creds = [c for c in self.data["credentials"]
                        if c["state"] == "confirmed" and c["generation"] == gen]
        return {"generation": gen, "users": len(self.data["users"]),
                "users_retired": sum(u["state"] == "retired" for u in self.data["users"].values()),
                "credentials_retired": sum(c["state"] == "retired" for c in self.data["credentials"]),
                "users_confirmed": len(active_users), "credentials_confirmed": len(active_creds),
                "credentials_in_history": len(self.data["credentials"]),
                "temporary_confirmed": sum(c["state"] == "confirmed" and c["generation"] == gen for c in self.data["temporary_pins"]),
                "temporary_retired": sum(c["state"] == "retired" for c in self.data["temporary_pins"]),
                "pending": sum(o["state"] in ("queued", "published", "transport_accepted", "dispatch_uncertain")
                               for o in self.data["operations"])}
