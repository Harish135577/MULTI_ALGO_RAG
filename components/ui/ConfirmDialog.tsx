"use client";

import { Button } from "./Button";
import { Modal, type ModalProps } from "./Modal";

type ConfirmDialogProps = Pick<ModalProps, "open" | "onClose" | "title"> & {
  description: string;
  confirmLabel?: string;
  onConfirm: () => void;
  variant?: "primary" | "danger";
  loading?: boolean;
};

export function ConfirmDialog({
  description, confirmLabel = "Confirm", onConfirm, variant = "danger", loading, ...modal
}: ConfirmDialogProps) {
  return (
    <Modal
      {...modal}
      size="sm"
      footer={
        <>
          <Button variant="outline" onClick={modal.onClose}>Cancel</Button>
          <Button variant={variant} loading={loading} onClick={onConfirm}>{confirmLabel}</Button>
        </>
      }
    >
      <p className="text-sm leading-6 text-secondary">{description}</p>
    </Modal>
  );
}
