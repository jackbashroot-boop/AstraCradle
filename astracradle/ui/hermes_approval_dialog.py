"""Modal approval dialog for Hermes privileged or mutating actions."""
from __future__ import annotations

import customtkinter as ctk


class HermesApprovalDialog(ctk.CTkToplevel):
    """Prompts the user on the main UI thread to approve or deny a single action.
    Defaults to `self.approved = False` if closed, cancelled, or timed out.
    """

    def __init__(self, owner: ctk.CTk | ctk.CTkToplevel, title: str, detail: str) -> None:
        super().__init__(owner)
        self.approved: bool = False
        self.title(str(title or "Hermes Action Approval"))
        self.geometry("620x420")
        self.resizable(True, True)
        self.transient(owner)
        self.protocol("WM_DELETE_WINDOW", self._on_deny)

        header = ctk.CTkLabel(
            self,
            text=str(title or "Approve Action?"),
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        header.pack(fill="x", padx=18, pady=(16, 8))

        sub = ctk.CTkLabel(
            self,
            text="Review the exact action details below. Approving authorizes only this single request.",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
            anchor="w",
            justify="left",
        )
        sub.pack(fill="x", padx=18, pady=(0, 8))

        box = ctk.CTkTextbox(self, wrap="word", height=240)
        box.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        box.insert("1.0", str(detail or ""))
        box.configure(state="disabled")

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=18, pady=(0, 16))

        deny_btn = ctk.CTkButton(
            btn_row,
            text="Deny (Default)",
            fg_color="#334155",
            hover_color="#475569",
            command=self._on_deny,
            width=140,
        )
        deny_btn.pack(side="right", padx=(8, 0))

        approve_btn = ctk.CTkButton(
            btn_row,
            text="Approve This Action",
            fg_color="#0284c7",
            hover_color="#0369a1",
            command=self._on_approve,
            width=170,
        )
        approve_btn.pack(side="right")

        try:
            self.lift()
            self.focus_force()
            self.grab_set()
        except Exception:
            pass

    def _on_approve(self) -> None:
        self.approved = True
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    def _on_deny(self) -> None:
        self.approved = False
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()
