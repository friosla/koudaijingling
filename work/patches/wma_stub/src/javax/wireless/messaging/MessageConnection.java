package javax.wireless.messaging;
import java.io.IOException;
import javax.microedition.io.Connection;
public interface MessageConnection extends Connection {
    Message newMessage(String type);
    void send(Message message) throws IOException;
}
