import java.io.IOException;
import javax.microedition.io.Connection;
import javax.microedition.io.Connector;
import javax.microedition.io.HttpConnection;

/** Local-only transport for the archived MIDlet. No SMS provider or external launcher. */
public final class LocalTransport {
    private static final String HOST = "127.0.0.1:15926";
    private static String endpoint(String uri) throws IOException {
        if (uri.startsWith("socket://")) return "socket://" + HOST;
        if (uri.startsWith("http://")) {
            int path=uri.indexOf('/',7);
            int query=uri.indexOf('?',7);
            if (query>=0 && (path<0 || query<path)) return "http://" + HOST + "/" + uri.substring(query);
            return "http://" + HOST + (path<0 ? "/" : uri.substring(path));
        }
        throw new IOException("Offline client: unsupported transport");
    }
    public static Connection open(String uri) throws IOException {
        return Connector.open(endpoint(uri));
    }
    public static Connection open(String uri, int mode, boolean timeouts) throws IOException {
        return Connector.open(endpoint(uri),mode,timeouts);
    }
    public static void setRequestProperty(HttpConnection connection,String name,String value) throws IOException {
        if (!"X-Online-Host".equals(name)) connection.setRequestProperty(name,value);
    }
}
