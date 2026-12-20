"""Reproducible labelled pHash evaluation. Run with python -m evaluate_phash."""

from io import BytesIO
from random import Random
from time import perf_counter

from PIL import Image, ImageDraw

from src.perceptual import hamming, perceptual_hash


def pattern(seed):
    rng = Random(seed)
    image = Image.new("RGB", (320, 240), "#f3ede0")
    draw = ImageDraw.Draw(image)
    for _ in range(100):
        x, y = rng.randrange(300), rng.randrange(220)
        box = (x, y, x + rng.randrange(5, 75), y + rng.randrange(5, 75))
        color = tuple(rng.randrange(256) for _ in range(3))
        rng.choice([draw.ellipse, draw.rectangle, draw.line])(box, fill=color)
    return image


def encoded(image, fmt, **kwargs):
    stream = BytesIO()
    image.save(stream, fmt, **kwargs)
    return stream.getvalue()


def labelled_pairs():
    for seed in range(40):
        base = pattern(seed)
        original = encoded(base, "PNG")
        yield original, encoded(base.resize((96, 72)), "PNG"), True
        yield original, encoded(base, "JPEG", quality=25), True
        yield original, encoded(base, "BMP"), True
        yield original, encoded(pattern(seed + 500), "PNG"), False
        # A new marker changes the content and is labelled a distinct design.
        marked = base.copy()
        ImageDraw.Draw(marked).rectangle((120, 80, 155, 115), fill="black")
        yield original, encoded(marked, "PNG"), False


def main():
    pairs = list(labelled_pairs())
    hashes = {}
    start = perf_counter()
    for left, right, _ in pairs:
        for data in (left, right):
            if data not in hashes:
                with Image.open(BytesIO(data)) as image:
                    hashes[data] = perceptual_hash(image)
    print(f"{len(hashes)} images decoded and hashed in {perf_counter() - start:.6f}s")
    samples = [(hashes[a], hashes[b], label) for a, b, label in pairs]
    print("threshold comparisons TP FP FN TN precision recall F1 comparison_ms")
    for limit in (0, 2, 5, 8, 10):
        start = perf_counter()
        predicted = [hamming(a, b) <= limit for a, b, _ in samples]
        elapsed = (perf_counter() - start) * 1000
        tp = sum(hit and label for hit, (_, _, label) in zip(predicted, samples))
        fp = sum(predicted) - tp
        fn = sum(label for _, _, label in samples) - tp
        tn = len(samples) - tp - fp - fn
        precision = tp / (tp + fp) if tp + fp else 0
        recall = tp / (tp + fn)
        f1 = 2 * tp / (2 * tp + fp + fn)
        print(limit, len(samples), tp, fp, fn, tn,
              f"{precision:.4f} {recall:.4f} {f1:.4f} {elapsed:.4f}")


if __name__ == "__main__":
    main()
