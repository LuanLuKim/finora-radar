"""Experimental local topic suggestion. Never returns a monetary conclusion."""
def classify(model, message, threshold=.90):
    if model is None or not message.strip():
        return None
    probabilities = model.predict_proba([message])[0]
    best = probabilities.argmax()
    if probabilities[best] < threshold:
        return None
    return str(model.classes_[best])
