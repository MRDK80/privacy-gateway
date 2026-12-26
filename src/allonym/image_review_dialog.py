"""Private GUI used by prepare-image; no terminal transcript fallback."""

from __future__ import annotations

import io

from allonym.image_ocr import ImageReview


def confirm_image_review(review: ImageReview) -> bool:
    # Keep both Tk and Pillow out of imports/help for base installations.
    import tkinter as tk

    from PIL import Image, ImageTk

    root = tk.Tk()
    approved = False
    try:
        root.title("Allonym — Local image review")
        root.geometry("1000x640")
        root.rowconfigure(1, weight=1)
        root.columnconfigure(0, weight=1)
        root.columnconfigure(1, weight=1)
        tk.Label(
            root, text="Compare the full image and transcript before preparing text."
        ).grid(
            row=0,
            column=0,
            columnspan=2,
            pady=8,
        )

        panel = tk.Frame(root)
        panel.grid(row=1, column=0, sticky="nsew", padx=8)
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(0, weight=1)
        canvas = tk.Canvas(panel, width=465, height=510)
        ybar = tk.Scrollbar(panel, orient="vertical", command=canvas.yview)
        xbar = tk.Scrollbar(panel, orient="horizontal", command=canvas.xview)
        canvas.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        with Image.open(io.BytesIO(review.png), formats=["PNG"]) as image:
            photo = ImageTk.PhotoImage(image, master=root)
        canvas.create_image(0, 0, image=photo, anchor="nw")
        canvas.configure(scrollregion=(0, 0, photo.width(), photo.height()))

        transcript_panel = tk.Frame(root)
        transcript_panel.grid(row=1, column=1, sticky="nsew", padx=8)
        transcript_panel.rowconfigure(0, weight=1)
        transcript_panel.columnconfigure(0, weight=1)
        text = tk.Text(transcript_panel, width=52, wrap="word", exportselection=False)
        text.insert("1.0", review.transcript)
        text.configure(state="disabled")
        text_scroll = tk.Scrollbar(
            transcript_panel, orient="vertical", command=text.yview
        )
        text.configure(yscrollcommand=text_scroll.set)
        text.grid(row=0, column=0, sticky="nsew")
        text_scroll.grid(row=0, column=1, sticky="ns")

        def confirm() -> None:
            nonlocal approved
            approved = True
            root.quit()

        root.protocol("WM_DELETE_WINDOW", root.quit)
        tk.Button(root, text="Cancel", command=root.quit).grid(row=2, column=0, pady=8)
        tk.Button(
            root, text="Transcript verified — prepare text", command=confirm
        ).grid(
            row=2,
            column=1,
            pady=8,
        )
        root.mainloop()
    finally:
        root.destroy()
    return approved
