"""Show the awning capabilities the private dashboard can verify."""


def manual_blocker(can_control, *, factory_control_verified, stop_feedback_verified):
    """Manual movement uses the factory control path with its built-in interlocks."""
    if not factory_control_verified:
        return "The app has no verified connection to the factory motor controls."
    if not stop_feedback_verified:
        return "The app cannot confirm the motor has stopped."
    if not can_control:
        return "Manual controls require the private owner dashboard."
    return None


def awning_html(can_control=False):
    # The installed dashboard has no factory motor or stop-feedback adapter.
    reason = manual_blocker(can_control, factory_control_verified=False, stop_feedback_verified=False)
    return f"""<section class="control-card awning-group" aria-labelledby="awning-heading">
<h2 id="awning-heading">Awning</h2>
<p class="detail">Use the coach’s awning switch. {reason}</p>
<details><summary>Why are Extend and Retract unavailable?</summary>
<dl class="awning-status">
<div><dt>Manual controls</dt><dd>Use the factory motor controls and interlocks</dd></div>
<div><dt>Motor stop feedback</dt><dd>Unavailable</dd></div>
<div><dt>Automatic retraction</dt><dd>Unavailable. The app needs verified gear and awning position to retract an open awning when you shift into Drive.</dd></div>
</dl></details></section>"""
