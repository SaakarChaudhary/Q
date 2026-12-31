import AppKit
import Carbon
import Foundation

// This app is the sole Apple Events sender. It has no public listener.
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let base = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Q Music")
let configURL = base.appendingPathComponent("connection.json")
struct Connection: Decodable { let server, identity: String }
struct Request: Decodable { let operation, argument, id: String; let expires: Double }
struct Reply: Encodable { let id, text: String }
var timer: Timer?
var script: NSAppleScript?

func apple(_ op: String, _ value: String) -> String {
    var details: NSDictionary?
    if script == nil, let url = Bundle.main.url(forResource:"Music", withExtension:"scpt") {
        script = NSAppleScript(contentsOf:url, error:&details)
    }
    guard let player = script else {return "The Mac music controller needs repair."}
    let event = NSAppleEventDescriptor(eventClass: AEEventClass(kASAppleScriptSuite),
        eventID: AEEventID(kASSubroutineEvent), targetDescriptor:nil,
        returnID:AEReturnID(kAutoGenerateReturnID), transactionID:AETransactionID(kAnyTransactionID))
    event.setParam(NSAppleEventDescriptor(string:"musiccommand"),forKeyword:AEKeyword(keyASSubroutineName))
    let args=NSAppleEventDescriptor.list()
    args.insert(NSAppleEventDescriptor(string:op),at:1)
    args.insert(NSAppleEventDescriptor(string:value),at:2)
    event.setParam(args,forKeyword:AEKeyword(keyDirectObject))
    let result=player.executeAppleEvent(event,error:&details)
    if let error=details {
        let code=error[NSAppleScript.errorNumber] as? Int ?? 0
        if code == -1743 || code == -1744 {return "Allow Q Music to control Music under System Settings → Privacy & Security → Automation on your Mac."}
        return "Apple Music couldn’t confirm this on your Mac (\(code))."
    }
    return String((result.stringValue ?? "Apple Music returned no result.").prefix(1800))
}

func control(_ r: Request) -> String {
    let remaining=r.expires-Date().timeIntervalSince1970
    guard remaining > 0, remaining <= 20, r.argument.count <= 120,
          !r.argument.unicodeScalars.contains(where: {CharacterSet.controlCharacters.contains($0)})
        else {return "Music request expired or invalid."}
    let value=r.argument
    switch r.operation {
    case "status","play","pause","stop","next","previous","outputs","library","playlists":
        guard value.isEmpty else {return "Invalid request."}
    case "track","playlist","search","create","add","output":
        guard !value.isEmpty else {return "Specify a name."}
    case "shuffle": guard ["on","off"].contains(value) else {return "Invalid shuffle mode."}
    case "repeat": guard ["one","all","off"].contains(value) else {return "Invalid repeat mode."}
    case "volume": guard value.isEmpty || (0...100).contains(Int(value) ?? -1) else {return "Choose 0 to 100."}
    case "rewind": guard (1...600).contains(Int(value) ?? -1) else {return "Invalid playback position."}
    case "sleep":
        guard let minutes=Int(value),(0...180).contains(minutes) else {return "Choose 1 to 180 minutes."}
        timer?.invalidate()
        timer=nil
        if minutes==0 {return "Music sleep timer cancelled."}
        timer=Timer.scheduledTimer(withTimeInterval:Double(minutes*60),repeats:false) { _ in
            _ = apple("pause","")
        }
        return "I’ll pause Apple Music on this Mac in \(minutes) minutes."
    default: return "Unsupported music control."
    }
    return apple(r.operation,value)
}

func connect(_ config: Connection) throws {
    let ssh=Process(), requests=Pipe(), answers=Pipe()
    ssh.executableURL=URL(fileURLWithPath:"/usr/bin/ssh")
    ssh.arguments=["-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","UseKeychain=yes",
        "-o","ConnectTimeout=8","-o","ServerAliveInterval=30","-o","ServerAliveCountMax=2",
        "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","-i",config.identity,"--",config.server,
        "cd ~/.hermes/jarvis-work && exec python3 -IBu music_control.py --bridge"]
    ssh.standardOutput=requests
    ssh.standardInput=answers
    ssh.standardError=FileHandle.nullDevice
    try ssh.run()
    defer { if ssh.isRunning {ssh.terminate()} }
    var data=Data()
    while ssh.isRunning {
        let chunk=requests.fileHandleForReading.availableData
        if chunk.isEmpty {break}
        data.append(chunk)
        if data.count>4096 {break}
        while let nl=data.firstIndex(of:10) {
            let req=try JSONDecoder().decode(Request.self,from:data[..<nl])
            data.removeSubrange(...nl)
            let text=DispatchQueue.main.sync {control(req)}
            var response=try JSONEncoder().encode(Reply(id:req.id,text:text))
            response.append(10)
            try answers.fileHandleForWriting.write(contentsOf:response)
        }
    }
}
signal(SIGPIPE,SIG_IGN)
DispatchQueue.global(qos:.utility).async {
    guard let data=try? Data(contentsOf:configURL),
          let config=try? JSONDecoder().decode(Connection.self,from:data) else {exit(1)}
    while true {
        do {try connect(config)} catch {}
        Thread.sleep(forTimeInterval:10)
    }
}
app.run()
