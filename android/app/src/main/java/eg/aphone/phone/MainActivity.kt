package eg.aphone.phone

import android.app.Activity
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * One screen, because the phone is a control surface and not a second program.
 *
 * Top: what the computer is waiting for, in the computer's own words, with a yes
 * and a no. Middle: ask it to do something. Bottom: what happened today.
 */
class MainActivity : Activity() {

    private val ui = Handler(Looper.getMainLooper())
    private val work = Executors.newSingleThreadExecutor()
    private lateinit var link: Link
    private lateinit var asks: LinearLayout
    private lateinit var taskBox: EditText
    private lateinit var answer: TextView

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        link = Link(intent.getStringExtra("host") ?: "192.168.1.10",
                    intent.getIntExtra("port", 47321),
                    intent.getStringExtra("device") ?: "phone")
        link.token = intent.getStringExtra("token") ?: ""

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 64, 48, 48)
            layoutDirection = LinearLayout.LAYOUT_DIRECTION_RTL
            setBackgroundColor(0xFF07090C.toInt())
        }

        root.addView(label("محتاج موافقتك", 22f, 0xFF2BE08B.toInt()))
        asks = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(asks)

        root.addView(label("اطلب من الكمبيوتر حاجة", 22f, 0xFF2BE08B.toInt()))
        taskBox = EditText(this).apply {
            hint = "مثال: رتّب مجلد التنزيلات"
            setTextColor(0xFFECF1F5.toInt())
            setHintTextColor(0xFF7A8794.toInt())
            inputType = InputType.TYPE_CLASS_TEXT
            gravity = Gravity.RIGHT
        }
        root.addView(taskBox)
        root.addView(Button(this).apply {
            text = "ابعت الطلب"
            setOnClickListener { ask() }
        })

        answer = label("", 16f, 0xFFECF1F5.toInt())
        root.addView(answer)

        root.addView(Button(this).apply {
            text = "اللي حصل النهاردة"
            setOnClickListener { today() }
        })

        setContentView(ScrollView(this).apply { addView(root) })
        refresh()
    }

    private fun label(text: String, size: Float, color: Int) =
        TextView(this).apply {
            this.text = text
            textSize = size
            setTextColor(color)
            setPadding(0, 24, 0, 8)
        }

    private fun onUi(block: () -> Unit) = ui.post(block)

    private fun refresh() {
        work.execute {
            val items = try {
                link.pending()
            } catch (e: Link.NotReachable) {
                onUi { answer.text = e.message }
                return@execute
            }
            onUi {
                asks.removeAllViews()
                if (items.length() == 0) {
                    asks.addView(label("مفيش حاجة مستنية موافقة", 15f, 0xFF7A8794.toInt()))
                }
                for (i in 0 until items.length()) {
                    val ask = items.getJSONObject(i)
                    asks.addView(card(ask))
                }
            }
        }
    }

    private fun card(ask: JSONObject): LinearLayout {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 24)
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        box.addView(label(ask.optString("label"), 18f, 0xFFECF1F5.toInt()))
        // the desktop's own sentence, word for word: the phone does not soften it
        box.addView(label(ask.optString("consequence"), 15f, 0xFFB4C0CC.toInt()))
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(Button(this).apply {
            text = "أيوه"
            setOnClickListener { decide(ask.optString("ask_id"), true) }
        })
        row.addView(Button(this).apply {
            text = "لأ"
            setOnClickListener { decide(ask.optString("ask_id"), false) }
        })
        box.addView(row)
        return box
    }

    private fun decide(askId: String, yes: Boolean) {
        work.execute {
            val answerText = try {
                val res = if (yes) link.approve(askId) else link.refuse(askId)
                if (res.optBoolean("ok")) "اتسجل قرارك" else res.optString("reason")
            } catch (e: Link.NotReachable) {
                e.message ?: "مش لاقي الكمبيوتر"
            }
            onUi { answer.text = answerText }
            refresh()
        }
    }

    private fun ask() {
        val task = taskBox.text.toString().trim()
        if (task.isEmpty()) {
            answer.text = "اكتب الطلب الأول"
            return
        }
        work.execute {
            val text = try {
                val res = link.requestTask(task)
                if (res.optBoolean("ok")) res.optString("note") else res.optString("reason")
            } catch (e: Link.NotReachable) {
                e.message ?: "مش لاقي الكمبيوتر"
            }
            onUi {
                answer.text = text
                taskBox.setText("")
            }
        }
    }

    private fun today() {
        work.execute {
            val text = try {
                link.report()
            } catch (e: Link.NotReachable) {
                e.message ?: "مش لاقي الكمبيوتر"
            }
            onUi { answer.text = text }
        }
    }

    override fun onDestroy() {
        work.shutdown()
        super.onDestroy()
    }
}
