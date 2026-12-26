# DataForge

DataForge checks image datasets for duplicate, low-resolution and unreadable files before model training.
It creates a [quality report](REFERENCE.md#architecture-and-report) so you can review flagged images and reduce the risk of the same photo appearing in both training and test data.
In a [test on 200 synthetic image pairs](results.txt), it found all 120 near-duplicate pairs and flagged 8 other pairs by mistake.
