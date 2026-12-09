"""選用功能（V6 自動校對）：需要額外安裝套件，不屬於 t2c 核心。

- segment：動漫人物去背遮罩（SkyTNT anime-segmentation 的 ISNet ONNX），給組版網點分「人物／背景」用。
- face_detect：動漫臉框偵測（deepghs/anime_face_detection 的 YOLO ONNX 模型），需要 `pip install onnxruntime numpy`。

沒裝這些套件時，t2c 與介面照常運作，只是沒有自動偵測。
"""
