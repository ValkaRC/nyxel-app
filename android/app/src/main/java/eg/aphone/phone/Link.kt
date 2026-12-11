package eg.aphone.phone

import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.InetSocketAddress
import java.net.Socket

/**
 * The phone side of the link: one line of JSON out, one line back, per call.
 *
 * This is the Kotlin translation of aphone/phoneclient.py, which is the version
 * that has tests behind it. Nothing here decides anything: the computer answers,
 * and this class hands the answer over. A refusal is an answer; only a network
 * failure throws, because the phone has to say a different sentence for it.
 */
class Link(var host: String, var port: Int = 47321, var deviceId: String = "phone") {

    var token: String = ""
    val paired: Boolean get() = token.isNotEmpty()

    class NotReachable(message: String) : Exception(message)

    private fun send(payload: JSONObject): JSONObject {
        payload.put("device_id", deviceId)
        if (token.isNotEmpty()) payload.put("token", token)
        val line = payload.toString() + "\n"
        try {
            Socket().use { sock ->
                sock.connect(InetSocketAddress(host, port), 5000)
                sock.soTimeout = 8000
                OutputStreamWriter(sock.getOutputStream(), "UTF-8").use { out ->
                    out.write(line)
                    out.flush()
                    val reader = BufferedReader(InputStreamReader(sock.getInputStream(), "UTF-8"))
                    val answer = reader.readLine() ?: throw NotReachable("مفيش رد من الكمبيوتر")
                    return JSONObject(answer)
                }
            }
        } catch (e: NotReachable) {
            throw e
        } catch (e: Exception) {
            throw NotReachable("مش لاقي الكمبيوتر على الشبكة")
        }
    }

    fun call(action: String, vararg fields: Pair<String, Any>): JSONObject {
        val payload = JSONObject()
        payload.put("action", action)
        for ((k, v) in fields) payload.put(k, v)
        return send(payload)
    }

    fun pair(code: String): JSONObject {
        val answer = call("pair", "code" to code, "name" to deviceId)
        if (answer.optBoolean("ok") && answer.has("token")) token = answer.getString("token")
        return answer
    }

    fun ping() = call("ping")
    fun plan(task: String) = call("plan", "task" to task)
    fun requestTask(task: String) = call("request_task", "task" to task, "device" to deviceId)
    fun waiting() = call("requests").optJSONArray("waiting") ?: org.json.JSONArray()
    fun report(day: String = "") = call("report", "day" to day).optString("text", "")
    fun pending() = call("pending").optJSONArray("open") ?: org.json.JSONArray()
    fun approve(askId: String) = call("approve", "ask_id" to askId, "device" to deviceId)
    fun refuse(askId: String) = call("refuse", "ask_id" to askId, "device" to deviceId)
    fun stop() = call("stop")
}
