from PIL import Image, ImageDraw, ImageFont


def build_icons():
    for size in (192, 512):
        image = Image.new("RGBA", (size, size), "#0F172A")
        draw = ImageDraw.Draw(image)
        pad = int(size * 0.14)
        draw.rounded_rectangle(
            [pad, pad, size - pad, size - pad],
            radius=int(size * 0.2),
            fill="#1E293B",
            outline="#38BDF8",
            width=max(2, int(size * 0.02)),
        )
        try:
            font = ImageFont.load_default(size=int(size * 0.34))
        except TypeError:
            font = ImageFont.load_default()
        draw.text((size / 2, size / 2), "BT", fill="#F9FAFB", anchor="mm", font=font)
        image.save(f"static/icon-{size}.png")
    print("Created static/icon-192.png and static/icon-512.png")


if __name__ == "__main__":
    build_icons()