"""Generate a crisp multi-resolution Windows .ico for Stardew i18n Studio."""
from PIL import Image, ImageDraw, ImageFont
import os


def make_icon(out_path: str) -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded dark-emerald background card with warm Stardew gold border
    d.rounded_rectangle((12, 12, 244, 244), radius=46, fill=(28, 48, 38, 255), outline=(228, 178, 64, 255), width=12)
    # Subtle inner highlight
    d.rounded_rectangle((28, 28, 228, 228), radius=34, fill=(36, 66, 50, 255))

    # Golden Stardew-inspired leaf / quill accent in top-right
    d.polygon([(164, 48), (212, 54), (196, 100), (156, 86)], fill=(116, 198, 92, 255))
    d.line([(160, 86), (206, 56)], fill=(235, 248, 200, 255), width=4)

    # Bold "{ }" braces representing JSON i18n
    gold = (246, 202, 82, 255)
    cream = (244, 247, 242, 255)
    # Left brace {
    d.arc((50, 68, 96, 124), start=180, end=270, fill=gold, width=14)
    d.line([(50, 96), (50, 120)], fill=gold, width=14)
    d.line([(36, 128), (50, 120)], fill=gold, width=14)
    d.line([(36, 128), (50, 136)], fill=gold, width=14)
    d.line([(50, 136), (50, 160)], fill=gold, width=14)
    d.arc((50, 132, 96, 188), start=90, end=180, fill=gold, width=14)

    # Right brace }
    d.arc((160, 68, 206, 124), start=270, end=360, fill=gold, width=14)
    d.line([(206, 96), (206, 120)], fill=gold, width=14)
    d.line([(220, 128), (206, 120)], fill=gold, width=14)
    d.line([(220, 128), (206, 136)], fill=gold, width=14)
    d.line([(206, 136), (206, 160)], fill=gold, width=14)
    d.arc((160, 132, 206, 188), start=0, end=90, fill=gold, width=14)

    # Center "RU" / translation bars
    d.rounded_rectangle((90, 98, 166, 116), radius=8, fill=cream)
    d.rounded_rectangle((90, 128, 150, 146), radius=8, fill=(134, 224, 124, 255))
    d.rounded_rectangle((90, 158, 166, 176), radius=8, fill=gold)

    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    img.save(out_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    make_icon("app.ico")
    print("Icon generated: app.ico")
